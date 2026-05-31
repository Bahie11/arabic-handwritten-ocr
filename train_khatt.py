"""
train_khatt.py
--------------
Fine-tunes the Arabic CRNN on the KHATT handwritten Arabic dataset.

Dataset source:
  https://huggingface.co/datasets/benhachem/KHATT
  Structure: train.zip + validation.zip — each contains paired .tif + .txt files.
  Each .tif is a handwritten Arabic text line; the .txt holds the ground-truth.

Pipeline:
  1. Download train.zip + validation.zip directly from HuggingFace
  2. Extract to  <project>/KHATT_data/{train,validation}/
  3. Build image-label pairs  (img.tif <-> img.txt in same directory)
  4. Fine-tune the existing ArabicCRNN architecture (same as train_arabic_ocr.py)
     - If a previous checkpoint exists it is loaded first (transfer learning)
  5. Save best checkpoint to  weights/arabic_ocr/best_arabic_ocr.pth
  6. Save training_report.json  (consumed by the quality gate in arabic_crnn_infer.py)

Usage:
  python train_khatt.py                          # 100 epochs, GPU auto-detect
  python train_khatt.py --epochs 150 --batch 32
  python train_khatt.py --skip-download          # reuse already-extracted data
"""

from __future__ import annotations

import os, sys, json, random, time, zipfile, argparse, io
from pathlib import Path
from typing import List, Tuple, Optional
from functools import partial

import numpy as np
import requests
import cv2
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
DATA_DIR    = os.path.join(BASE_DIR, "KHATT_data")
WEIGHTS_DIR = os.path.join(BASE_DIR, "weights", "arabic_ocr")

TRAIN_URL = "https://huggingface.co/datasets/benhachem/KHATT/resolve/main/data/train.zip"
VAL_URL   = "https://huggingface.co/datasets/benhachem/KHATT/resolve/main/data/validation.zip"


# ─────────────────────────────────────────────────────────────────────────────
# 1. Download + Extract
# ─────────────────────────────────────────────────────────────────────────────

def _download_zip(url: str, dest_dir: str, split_name: str) -> str:
    """Download a zip from `url` and extract to dest_dir/split_name/. Returns dest path."""
    out_dir = os.path.join(dest_dir, split_name)
    if os.path.isdir(out_dir) and any(Path(out_dir).rglob("*.tif")):
        print(f"[data] {split_name}: already extracted at {out_dir}")
        return out_dir

    os.makedirs(out_dir, exist_ok=True)
    zip_path = os.path.join(dest_dir, f"{split_name}.zip")

    if not os.path.isfile(zip_path):
        print(f"[data] Downloading {split_name}.zip from HuggingFace ...")
        resp = requests.get(url, stream=True, timeout=120)
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        done  = 0
        with open(zip_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total:
                    pct = done / total * 100
                    print(f"\r  {pct:5.1f}%  {done/1e6:.1f}/{total/1e6:.1f} MB", end="", flush=True)
        print()

    print(f"[data] Extracting {split_name}.zip ...")
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(out_dir)
    print(f"[data] Extracted to {out_dir}")
    return out_dir


def _collect_pairs(data_dir: str) -> List[Tuple[str, str]]:
    """
    Walk data_dir recursively.
    For each .txt file, find the matching .tif (same stem, same or parent dir).
    Returns list of (image_path, label_text).
    """
    pairs: List[Tuple[str, str]] = []
    for txt_path in sorted(Path(data_dir).rglob("*.txt")):
        label = txt_path.read_text(encoding="utf-8", errors="replace").strip()
        if not label:
            continue
        # Match .tif with same stem
        tif_path = txt_path.with_suffix(".tif")
        if not tif_path.is_file():
            # Sometimes the image is in an adjacent sibling dir
            tif_path = txt_path.parent.parent / (txt_path.stem + ".tif")
        if tif_path.is_file():
            pairs.append((str(tif_path), label))
    return pairs


def load_khatt(skip_download: bool = False) -> Tuple[List, List]:
    """Download, extract, and return (train_pairs, val_pairs)."""
    os.makedirs(DATA_DIR, exist_ok=True)

    if not skip_download:
        train_dir = _download_zip(TRAIN_URL, DATA_DIR, "train")
        val_dir   = _download_zip(VAL_URL,   DATA_DIR, "validation")
    else:
        train_dir = os.path.join(DATA_DIR, "train")
        val_dir   = os.path.join(DATA_DIR, "validation")

    train_pairs = _collect_pairs(train_dir)
    val_pairs   = _collect_pairs(val_dir)

    print(f"[data] KHATT train: {len(train_pairs)} samples")
    print(f"[data] KHATT val  : {len(val_pairs)} samples")

    if not train_pairs:
        raise RuntimeError(
            f"No image-label pairs found in {train_dir}.\n"
            "Check that the zip extracted correctly and contains paired .tif/.txt files."
        )
    return train_pairs, val_pairs


# ─────────────────────────────────────────────────────────────────────────────
# 2. Dataset
# ─────────────────────────────────────────────────────────────────────────────

class KHATTDataset(Dataset):
    """
    Loads KHATT .tif line images + text labels.
    Preprocesses to grayscale (64 x 512) — wider than our previous 256-width
    because KHATT line images are wider (full Arabic text lines).
    """
    TARGET_H = 64
    TARGET_W = 512   # wider than crop-word dataset

    def __init__(self, pairs: List[Tuple[str, str]], augment: bool = False):
        self.pairs   = pairs
        self.augment = augment

    def __len__(self) -> int:
        return len(self.pairs)

    def _load_tif(self, path: str) -> np.ndarray:
        """cv2.imread handles .tif; fallback to PIL for exotic encodings."""
        img = cv2.imread(path)
        if img is None:
            try:
                from PIL import Image as PILImage  # type: ignore
                img = np.array(PILImage.open(path).convert("RGB"))
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            except Exception:
                return np.zeros((self.TARGET_H, self.TARGET_W, 3), dtype=np.uint8)
        return img

    def _preprocess(self, img_path: str) -> np.ndarray:
        img  = self._load_tif(img_path)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape

        # Preserve aspect ratio, fit into (TARGET_H, TARGET_W)
        scale   = self.TARGET_H / max(h, 1)
        new_w   = min(int(w * scale), self.TARGET_W)
        resized = cv2.resize(gray, (new_w, self.TARGET_H), interpolation=cv2.INTER_LANCZOS4)

        canvas = np.full((self.TARGET_H, self.TARGET_W), 255, dtype=np.uint8)
        canvas[:, :new_w] = resized

        if self.augment:
            # Gaussian noise
            if random.random() < 0.35:
                sigma = random.uniform(2, 8)
                noise = np.random.normal(0, sigma, canvas.shape).astype(np.int16)
                canvas = np.clip(canvas.astype(np.int16) + noise, 0, 255).astype(np.uint8)
            # Brightness jitter
            if random.random() < 0.35:
                canvas = np.clip(canvas * random.uniform(0.75, 1.25), 0, 255).astype(np.uint8)
            # Blur
            if random.random() < 0.25:
                k = random.choice([3, 5])
                canvas = cv2.GaussianBlur(canvas, (k, k), 0)
            # Random thin/thicken strokes
            if random.random() < 0.2:
                k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
                canvas = (cv2.erode(canvas, k) if random.random() < 0.5
                          else cv2.dilate(canvas, k))

        arr = canvas.astype(np.float32) / 255.0
        return arr[np.newaxis, :, :]  # (1, H, W)

    def __getitem__(self, idx: int):
        img_path, label = self.pairs[idx]
        img = self._preprocess(img_path)
        return torch.tensor(img, dtype=torch.float32), label


# ─────────────────────────────────────────────────────────────────────────────
# 3. Character set
# ─────────────────────────────────────────────────────────────────────────────

ARABIC_BASE = (
    "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"
    "أإآءةؤئى"
    "0123456789"
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"   # Arabic-Indic digits
    " /-:.,؟،؛()لاًٌٍَُِّْ"
)
BLANK_IDX = 0


def build_charset(pairs: List[Tuple]) -> Tuple[list, dict]:
    chars: set = set(ARABIC_BASE)
    for _, label in pairs:
        chars.update(label)
    char_list = ["<BLANK>"] + sorted(chars)
    return char_list, {c: i for i, c in enumerate(char_list)}


def encode_label(label: str, char_to_idx: dict) -> List[int]:
    return [char_to_idx[c] for c in label if c in char_to_idx]


def decode_ctc(indices: List[int], char_list: list) -> str:
    out, prev = [], BLANK_IDX
    for idx in indices:
        if idx != prev and idx != BLANK_IDX and idx < len(char_list):
            out.append(char_list[idx])
        prev = idx
    return "".join(out)


def collate_fn(batch, char_to_idx: dict):
    images, labels = zip(*batch)
    images  = torch.stack(images)
    encoded = [torch.tensor(encode_label(l, char_to_idx), dtype=torch.long) for l in labels]
    lengths = torch.tensor([len(e) for e in encoded], dtype=torch.long)
    targets = torch.cat(encoded) if any(len(e) > 0 for e in encoded) else torch.zeros(1, dtype=torch.long)
    return images, targets, lengths, list(labels)


# ─────────────────────────────────────────────────────────────────────────────
# 4. CRNN model (wider — matches 512-wide input)
# ─────────────────────────────────────────────────────────────────────────────

class ArabicCRNN(nn.Module):
    """
    Compatible with train_arabic_ocr.py's ArabicCRNN but with wider input support.
    Input:  (B, 1, 64, 512)
    Output: log_softmax over num_classes
    """
    def __init__(self, num_classes: int, rnn_hidden: int = 256,
                 rnn_layers: int = 2, dropout: float = 0.3):
        super().__init__()
        self.rnn_hidden = rnn_hidden
        self.rnn_layers = rnn_layers

        self.cnn = nn.Sequential(
            # 64x512 -> 32x256
            nn.Conv2d(1, 64, 3, padding=1), nn.BatchNorm2d(64), nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            # 32x256 -> 16x128
            nn.Conv2d(64, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            # 16x128 -> 8x128
            nn.Conv2d(128, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(inplace=True),
            nn.Conv2d(256, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(inplace=True),
            nn.MaxPool2d((2, 1)),
            # 8x128 -> 4x128
            nn.Conv2d(256, 512, 3, padding=1), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
            nn.Dropout2d(dropout),
            nn.MaxPool2d((2, 1)),
            # 4x128 -> 2x128
            nn.Conv2d(512, 512, 3, padding=1), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
            nn.MaxPool2d((2, 1)),
            # 2x128 -> 1x128
            nn.Conv2d(512, 512, (2, 1)), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
        )
        self.rnn = nn.LSTM(
            512, rnn_hidden, num_layers=rnn_layers,
            bidirectional=True, batch_first=True,
            dropout=dropout if rnn_layers > 1 else 0.0,
        )
        self.dropout = nn.Dropout(dropout)
        self.fc      = nn.Linear(rnn_hidden * 2, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        f = self.cnn(x)            # (B, 512, 1, W')
        f = f.squeeze(2)           # (B, 512, W')
        f = f.permute(0, 2, 1)     # (B, W', 512)
        f, _ = self.rnn(f)         # (B, W', 512)
        f = self.dropout(f)
        return self.fc(f).log_softmax(2)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Metrics
# ─────────────────────────────────────────────────────────────────────────────

def _edit(a: str, b: str) -> int:
    if len(a) < len(b): a, b = b, a
    if not b: return len(a)
    prev = list(range(len(b) + 1))
    for c1 in a:
        curr = [prev[0] + 1]
        for j, c2 in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[-1] + 1, prev[j] + (c1 != c2)))
        prev = curr
    return prev[-1]

def cer(pred: str, tgt: str) -> float:
    return (_edit(pred, tgt) / max(len(tgt), 1)) if tgt else (0.0 if not pred else 1.0)

def wer(pred: str, tgt: str) -> float:
    pw, tw = pred.split(), tgt.split()
    return (_edit(" ".join(pw), " ".join(tw)) / max(len(" ".join(tw)), 1)) if tw else (0.0 if not pw else 1.0)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Training loop
# ─────────────────────────────────────────────────────────────────────────────

def train(train_pairs: List[Tuple], val_pairs: List[Tuple],
          epochs: int, batch_size: int, lr: float,
          device: str, resume: bool, patience: int) -> str:

    all_pairs = train_pairs + val_pairs
    char_list, c2i = build_charset(all_pairs)
    num_classes = len(char_list)
    print(f"[train] Charset: {num_classes} chars  |  "
          f"Train: {len(train_pairs)}  Val: {len(val_pairs)}")

    os.makedirs(WEIGHTS_DIR, exist_ok=True)
    with open(os.path.join(WEIGHTS_DIR, "charset.json"), "w", encoding="utf-8") as f:
        json.dump(char_list, f, ensure_ascii=False)

    collate   = partial(collate_fn, char_to_idx=c2i)
    pin       = device == "cuda"
    train_ds  = KHATTDataset(train_pairs, augment=True)
    val_ds    = KHATTDataset(val_pairs,   augment=False)
    train_dl  = DataLoader(train_ds, batch_size, shuffle=True,
                           collate_fn=collate, num_workers=0, drop_last=True, pin_memory=pin)
    val_dl    = DataLoader(val_ds,   batch_size, shuffle=False,
                           collate_fn=collate, num_workers=0, pin_memory=pin)

    model    = ArabicCRNN(num_classes).to(device)
    best_path = os.path.join(WEIGHTS_DIR, "best_arabic_ocr.pth")

    # ── Transfer learning: load previous weights if compatible ────────────────
    start_epoch = 1
    if resume and os.path.isfile(best_path):
        print(f"[train] Loading previous checkpoint for transfer learning ...")
        ckpt = torch.load(best_path, map_location=device, weights_only=False)
        prev_classes = ckpt.get("num_classes", 0)
        if prev_classes == num_classes:
            model.load_state_dict(ckpt["state_dict"])
            start_epoch = ckpt.get("epoch", 1) + 1
            print(f"[train] Resumed from epoch {start_epoch - 1}  (same charset)")
        else:
            print(f"[train] Charset mismatch ({prev_classes} vs {num_classes}) — training from scratch")

    print(f"[train] Model: {model.n_params():,} parameters | Device: {device}")
    if device == "cuda":
        gpu = torch.cuda.get_device_name(0)
        vram = torch.cuda.get_device_properties(0).total_memory / 1e9
        print(f"[train] GPU: {gpu}  |  VRAM: {vram:.1f} GB")

    criterion = nn.CTCLoss(blank=BLANK_IDX, zero_infinity=True)
    optimizer = optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = optim.lr_scheduler.CosineAnnealingWarmRestarts(optimizer, T_0=15, T_mult=2)

    best_cer     = float("inf")
    best_loss    = float("inf")
    no_improve   = 0
    history      = []

    print(f"\n[train] Starting training — {epochs} epochs, patience={patience}")
    print("-" * 72)
    print(f"  {'Ep':>4}  {'TrnLoss':>9}  {'ValLoss':>9}  {'CER':>7}  {'WER':>7}  {'LR':>9}  {'Time':>6}")
    print("-" * 72)

    for epoch in range(start_epoch, start_epoch + epochs):
        t0 = time.time()

        # ── Train ─────────────────────────────────────────────────────────────
        model.train()
        trn_loss, n_batches = 0.0, 0
        for imgs, targets, lengths, _ in train_dl:
            imgs    = imgs.to(device, non_blocking=True)
            targets = targets.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            out   = model(imgs)
            out_t = out.permute(1, 0, 2)
            T     = out_t.size(0)
            in_len = torch.full((imgs.size(0),), T, dtype=torch.long, device=device)
            loss  = criterion(out_t, targets, in_len, lengths.to(device))
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            trn_loss += loss.item()
            n_batches += 1

        scheduler.step()
        avg_trn = trn_loss / max(n_batches, 1)

        # ── Validate ──────────────────────────────────────────────────────────
        model.eval()
        val_loss, val_batches = 0.0, 0
        preds, gts = [], []
        with torch.no_grad():
            for imgs, targets, lengths, raw_labels in val_dl:
                imgs    = imgs.to(device, non_blocking=True)
                tgts    = targets.to(device, non_blocking=True)
                out     = model(imgs)
                out_t   = out.permute(1, 0, 2)
                T       = out_t.size(0)
                in_len  = torch.full((imgs.size(0),), T, dtype=torch.long, device=device)
                loss    = criterion(out_t, tgts, in_len, lengths.to(device))
                val_loss += loss.item()
                val_batches += 1
                for i, seq in enumerate(out.argmax(2).cpu().numpy()):
                    preds.append(decode_ctc(seq.tolist(), char_list))
                    if i < len(raw_labels):
                        gts.append(raw_labels[i])

        avg_val = val_loss / max(val_batches, 1)
        avg_cer = float(np.mean([cer(p, g) for p, g in zip(preds, gts)])) if preds else 1.0
        avg_wer = float(np.mean([wer(p, g) for p, g in zip(preds, gts)])) if preds else 1.0
        cur_lr  = optimizer.param_groups[0]["lr"]
        elapsed = time.time() - t0

        improved = avg_val < best_loss
        marker   = ""
        if improved:
            best_loss  = avg_val
            best_cer   = avg_cer
            no_improve = 0
            marker     = " *"
            torch.save({
                "epoch":       epoch,
                "state_dict":  model.state_dict(),
                "char_list":   char_list,
                "val_loss":    avg_val,
                "val_cer":     avg_cer,
                "val_wer":     avg_wer,
                "num_classes": num_classes,
            }, best_path)
        else:
            no_improve += 1

        print(f"  {epoch:4d}  {avg_trn:9.4f}  {avg_val:9.4f}  {avg_cer:6.2%}  "
              f"{avg_wer:6.2%}  {cur_lr:9.2e}  {elapsed:5.1f}s{marker}")

        history.append({
            "epoch": epoch, "train_loss": round(avg_trn, 5),
            "val_loss": round(avg_val, 5), "val_cer": round(avg_cer, 4),
            "val_wer": round(avg_wer, 4),
        })

        # Sample predictions every 10 epochs
        if epoch % 10 == 0 and preds:
            print("       --- Sample predictions ---")
            for p, g in list(zip(preds[:3], gts[:3])):
                try:
                    print(f"       GT:   {g[:70]}")
                    print(f"       Pred: {p[:70]}")
                except UnicodeEncodeError:
                    print("       [Arabic text — encoding hidden]")

        # Early stopping
        if no_improve >= patience:
            print(f"\n[train] Early stopping at epoch {epoch} (no improvement for {patience} epochs)")
            break

    # ── Save training report ───────────────────────────────────────────────────
    report = {
        "dataset":          "KHATT",
        "train_samples":    len(train_pairs),
        "val_samples":      len(val_pairs),
        "best_val_cer":     round(best_cer, 4),
        "best_val_loss":    round(best_loss, 5),
        "num_classes":      num_classes,
        "history":          history,
    }
    report_path = os.path.join(WEIGHTS_DIR, "training_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(f"\n{'='*72}")
    print(f"  Training complete!")
    print(f"  Best val CER : {best_cer:.2%}")
    print(f"  Best val loss: {best_loss:.4f}")
    print(f"  Checkpoint   : {best_path}")
    print(f"  Report       : {report_path}")
    if best_cer < 0.50:
        print(f"  ✅ CER < 50% — CRNN quality gate will be UNLOCKED on next run")
    else:
        print(f"  ⚠️  CER ≥ 50% — CRNN quality gate remains ACTIVE (pipeline uses EasyOCR)")
    print(f"{'='*72}\n")

    return best_path


# ─────────────────────────────────────────────────────────────────────────────
# 7. CLI
# ─────────────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Train CRNN on KHATT Arabic handwriting dataset")
    ap.add_argument("--epochs",        type=int,   default=100, help="Training epochs (default: 100)")
    ap.add_argument("--batch",         type=int,   default=32,  help="Batch size (default: 32)")
    ap.add_argument("--lr",            type=float, default=3e-4, help="Learning rate (default: 3e-4)")
    ap.add_argument("--patience",      type=int,   default=20,  help="Early-stopping patience")
    ap.add_argument("--skip-download", action="store_true",     help="Skip download if data already present")
    ap.add_argument("--no-resume",     action="store_true",     help="Force training from scratch (ignore existing weights)")
    ap.add_argument("--cpu",           action="store_true",     help="Force CPU even if GPU is available")
    args = ap.parse_args()

    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    device = "cpu" if args.cpu else ("cuda" if torch.cuda.is_available() else "cpu")
    print(f"\n{'='*72}")
    print(f"  KHATT Arabic Handwriting CRNN Training")
    print(f"  Device: {device}  |  Epochs: {args.epochs}  |  Batch: {args.batch}")
    print(f"{'='*72}\n")

    if device == "cpu":
        print("[warn] GPU not detected — training on CPU will be VERY SLOW.")
        print("       Expect ~5-10 min/epoch. Consider running on a GPU machine.\n")

    # Load data
    train_pairs, val_pairs = load_khatt(skip_download=args.skip_download)

    # Train
    train(
        train_pairs = train_pairs,
        val_pairs   = val_pairs,
        epochs      = args.epochs,
        batch_size  = args.batch,
        lr          = args.lr,
        device      = device,
        resume      = not args.no_resume,
        patience    = args.patience,
    )


if __name__ == "__main__":
    main()
