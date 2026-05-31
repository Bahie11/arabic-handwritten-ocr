"""
run_ocr_training.py
-------------------
Trains the Arabic OCR CRNN model on the LOCAL dataset at:
  D:\\InsurTech hackathon\\Arabic OCR\\

Dataset structure:
  imgs_scans/        -> paragraph scan images (.jpg / .png)
  labels/paragraph_labels_cleaned.csv  -> image_path, text

The CSV image_path column uses the Kaggle path prefix:
  /kaggle/input/arabic-ocr-project-dataset/imgs_scans/<filename>
which is automatically remapped to the local imgs_scans/ folder.

GPU-ONLY: the script will raise an error and exit if CUDA is not available.
Runs for --epochs (default 30) epochs, saves best checkpoint to:
  weights/arabic_ocr/best_arabic_ocr.pth

Usage:
  python run_ocr_training.py
  python run_ocr_training.py --epochs 50 --batch-size 32
"""

import os
import sys
import argparse
import csv
import json
import random
from pathlib import Path
from functools import partial
from typing import List, Tuple, Dict

import numpy as np                      # type: ignore
import cv2                              # type: ignore
import torch                            # type: ignore
import torch.nn as nn                   # type: ignore
import torch.optim as optim             # type: ignore
from torch.utils.data import Dataset, DataLoader  # type: ignore

# ─────────────────────────────────────────────────────────────────────────────
# Paths
# ─────────────────────────────────────────────────────────────────────────────
BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
OCR_DIR     = os.path.join(BASE_DIR, "Arabic OCR")
IMGS_DIR    = os.path.join(OCR_DIR, "imgs_scans")
CSV_FILE    = os.path.join(OCR_DIR, "labels", "paragraph_labels_cleaned.csv")
WEIGHTS_DIR = os.path.join(BASE_DIR, "weights", "arabic_ocr")

# ─────────────────────────────────────────────────────────────────────────────
# Step 1 – Load & remap image-label pairs from the cleaned CSV
# ─────────────────────────────────────────────────────────────────────────────
def load_pairs() -> List[Tuple[str, str]]:
    """Read paragraph_labels_cleaned.csv and remap Kaggle paths to local."""
    print(f"[data] Reading CSV: {CSV_FILE}")
    pairs: List[Tuple[str, str]] = []
    skipped_empty = 0
    skipped_missing = 0

    with open(CSV_FILE, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            img_path_raw = row.get("image_path", "").strip()
            label = row.get("text", "").strip()

            if not label:
                skipped_empty += 1
                continue

            # The CSV stores Kaggle paths: /kaggle/input/arabic-ocr-project-dataset/imgs_scans/<name>
            # Extract just the filename
            filename = os.path.basename(img_path_raw)
            local_path = os.path.join(IMGS_DIR, filename)

            if not os.path.isfile(local_path):
                skipped_missing += 1
                continue

            pairs.append((local_path, label))

    print(f"[data] Loaded : {len(pairs)} valid pairs")
    print(f"[data] Skipped: {skipped_empty} empty-label, {skipped_missing} missing-file")
    return pairs


# ─────────────────────────────────────────────────────────────────────────────
# Step 2 – Character set
# ─────────────────────────────────────────────────────────────────────────────
ARABIC_BASE = (
    "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"
    "أإآءةؤئى"
    "0123456789"
    "٠١٢٣٤٥٦٧٨٩"
    " /-:.,؟،؛()"
)
BLANK_IDX = 0


def build_charset(pairs: List[Tuple[str, str]]) -> Tuple[List[str], Dict[str, int]]:
    chars: set = set(ARABIC_BASE)
    for _, label in pairs:
        chars.update(label)
    char_list = ["<BLANK>"] + sorted(chars)
    char_to_idx = {c: i for i, c in enumerate(char_list)}
    return char_list, char_to_idx


def encode_label(label: str, char_to_idx: Dict[str, int]) -> List[int]:
    return [char_to_idx[c] for c in label if c in char_to_idx]


def collate_fn(batch, char_to_idx: Dict[str, int]):
    images, labels = zip(*batch)
    images   = torch.stack(list(images))
    encoded  = [torch.tensor(encode_label(l, char_to_idx), dtype=torch.long) for l in labels]
    lengths  = torch.tensor([len(e) for e in encoded], dtype=torch.long)
    targets  = torch.cat(encoded)
    return images, targets, lengths, labels


# ─────────────────────────────────────────────────────────────────────────────
# Step 3 – Dataset
# ─────────────────────────────────────────────────────────────────────────────
class ArabicOCRDataset(Dataset):
    TARGET_H = 32
    TARGET_W = 128

    def __init__(self, pairs: List[Tuple[str, str]], augment: bool = False):
        self.pairs   = pairs
        self.augment = augment

    def __len__(self):
        return len(self.pairs)

    def _preprocess(self, img_path: str) -> np.ndarray:
        img = cv2.imread(img_path)
        if img is None:
            return np.zeros((1, self.TARGET_H, self.TARGET_W), dtype=np.float32)
        gray  = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        h, w  = gray.shape
        new_w = max(1, min(int(w * self.TARGET_H / h), self.TARGET_W))
        resized = cv2.resize(gray, (new_w, self.TARGET_H))
        canvas = np.zeros((self.TARGET_H, self.TARGET_W), dtype=np.uint8)
        canvas[:, :new_w] = resized
        if self.augment:
            if random.random() < 0.3:
                canvas = cv2.GaussianBlur(canvas, (3, 3), 0)
            if random.random() < 0.3:
                noise  = np.random.randint(-20, 20, canvas.shape, dtype=np.int16)
                canvas = np.clip(canvas.astype(np.int16) + noise, 0, 255).astype(np.uint8)
        arr = canvas.astype(np.float32) / 255.0
        return arr[np.newaxis, :, :]     # (1, H, W)

    def __getitem__(self, idx):
        img_path, label = self.pairs[idx]
        img = self._preprocess(img_path)
        return torch.tensor(img, dtype=torch.float32), label


# ─────────────────────────────────────────────────────────────────────────────
# Step 4 – CRNN model
# ─────────────────────────────────────────────────────────────────────────────
class ArabicCRNN(nn.Module):
    def __init__(self, num_classes: int):
        super().__init__()
        self.cnn = nn.Sequential(
            nn.Conv2d(1, 64,  3, padding=1), nn.ReLU(), nn.MaxPool2d(2, 2),
            nn.Conv2d(64, 128, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2, 2),
            nn.Conv2d(128, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(),
            nn.Conv2d(256, 256, 3, padding=1), nn.ReLU(), nn.MaxPool2d((2, 1)),
            nn.Conv2d(256, 512, 3, padding=1), nn.BatchNorm2d(512), nn.ReLU(),
            nn.Conv2d(512, 512, 3, padding=1), nn.ReLU(), nn.MaxPool2d((2, 1)),
            nn.Conv2d(512, 512, (2, 1)),       nn.ReLU(),
        )
        self.lstm = nn.LSTM(512, 256, bidirectional=True, batch_first=True)
        self.fc   = nn.Linear(512, num_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        feat = self.cnn(x)                   # (B, 512, 1, W')
        b, c, h, w = feat.size()
        feat = feat.squeeze(2).permute(0, 2, 1)  # (B, W', 512)
        out, _ = self.lstm(feat)             # (B, W', 512)
        out = self.fc(out)                   # (B, W', num_classes)
        return out.log_softmax(2)


# ─────────────────────────────────────────────────────────────────────────────
# Step 5 – Training loop
# ─────────────────────────────────────────────────────────────────────────────
def train(pairs:       List[Tuple[str, str]],
          epochs:      int   = 30,
          batch_size:  int   = 16,
          lr:          float = 1e-3,
          val_split:   float = 0.1,
          device:      str   = "cuda") -> str:

    print(f"\n[train] Building charset from {len(pairs)} samples...")
    char_list, char_to_idx = build_charset(pairs)
    num_classes = len(char_list)
    print(f"[train] Charset size: {num_classes}")

    os.makedirs(WEIGHTS_DIR, exist_ok=True)
    charset_path = os.path.join(WEIGHTS_DIR, "charset.json")
    with open(charset_path, "w", encoding="utf-8") as f:
        json.dump(char_list, f, ensure_ascii=False, indent=2)
    print(f"[train] Charset saved → {charset_path}")

    # Split
    random.shuffle(pairs)
    n_val  = max(1, int(len(pairs) * val_split))
    val_p  = pairs[:n_val]
    trn_p  = pairs[n_val:]
    print(f"[train] Train: {len(trn_p)} | Val: {len(val_p)}")

    trn_ds = ArabicOCRDataset(trn_p, augment=True)
    val_ds = ArabicOCRDataset(val_p, augment=False)

    collate = partial(collate_fn, char_to_idx=char_to_idx)
    trn_dl  = DataLoader(trn_ds, batch_size=batch_size, shuffle=True,
                         collate_fn=collate, num_workers=0, drop_last=True)
    val_dl  = DataLoader(val_ds, batch_size=batch_size, shuffle=False,
                         collate_fn=collate, num_workers=0)

    model     = ArabicCRNN(num_classes).to(device)
    criterion = nn.CTCLoss(blank=BLANK_IDX, zero_infinity=True)
    optimizer = optim.Adam(model.parameters(), lr=lr)
    scheduler = optim.lr_scheduler.StepLR(optimizer, step_size=10, gamma=0.5)

    best_val_loss = float("inf")
    best_path     = os.path.join(WEIGHTS_DIR, "best_arabic_ocr.pth")

    print(f"\n[train] Starting {epochs} epochs on {device} ...")
    print(f"  Batch size : {batch_size}")
    print(f"  LR         : {lr}")
    print("-" * 60)

    for epoch in range(1, epochs + 1):
        # ── Train ─────────────────────────────────────────────────────────────
        model.train()
        trn_loss = 0.0
        for imgs, targets, lengths, _ in trn_dl:
            imgs    = imgs.to(device)
            targets = targets.to(device)
            out     = model(imgs)                      # (B, W', C)
            out_t   = out.permute(1, 0, 2)             # (T, B, C) for CTC
            T       = out_t.size(0)
            in_lens = torch.full((imgs.size(0),), T, dtype=torch.long)
            loss    = criterion(out_t, targets, in_lens, lengths)
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            trn_loss += loss.item()
        trn_loss /= max(len(trn_dl), 1)

        # ── Validate ──────────────────────────────────────────────────────────
        model.eval()
        val_loss = 0.0
        with torch.no_grad():
            for imgs, targets, lengths, _ in val_dl:
                imgs    = imgs.to(device)
                targets = targets.to(device)
                out     = model(imgs)
                out_t   = out.permute(1, 0, 2)
                T       = out_t.size(0)
                in_lens = torch.full((imgs.size(0),), T, dtype=torch.long)
                loss    = criterion(out_t, targets, in_lens, lengths)
                val_loss += loss.item()
        val_loss /= max(len(val_dl), 1)

        scheduler.step()

        status = "✓ best" if val_loss < best_val_loss else ""
        print(f"  Epoch {epoch:3d}/{epochs} | train={trn_loss:.4f} | val={val_loss:.4f}  {status}")

        if val_loss < best_val_loss:
            best_val_loss = val_loss
            torch.save({
                "epoch":      epoch,
                "state_dict": model.state_dict(),
                "char_list":  char_list,
                "val_loss":   val_loss,
            }, best_path)

    print("-" * 60)
    print(f"[train] Done. Best val_loss = {best_val_loss:.4f}")
    print(f"[train] Best model → {best_path}")
    return best_path


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Train Arabic OCR CRNN on local dataset (GPU only)")
    parser.add_argument("--epochs",     type=int,   default=30,  help="Number of training epochs")
    parser.add_argument("--batch-size", type=int,   default=16,  help="Batch size")
    parser.add_argument("--lr",         type=float, default=1e-3, help="Learning rate")
    parser.add_argument("--val-split",  type=float, default=0.1, help="Validation fraction")
    args = parser.parse_args()

    # ── GPU enforcement ───────────────────────────────────────────────────────
    if not torch.cuda.is_available():
        print("[ERROR] CUDA GPU not found. This script requires a GPU.")
        print("        If you are running on a machine without a GPU, "
              "use train_arabic_ocr.py instead (CPU/GPU auto-detect).")
        sys.exit(1)

    device = "cuda"
    gpu_name = torch.cuda.get_device_name(0)
    print(f"[device] GPU detected: {gpu_name}")
    print(f"[device] CUDA version : {torch.version.cuda}")

    # ── Data ─────────────────────────────────────────────────────────────────
    pairs = load_pairs()
    if not pairs:
        print("[ERROR] No valid image-label pairs found. Check your dataset path.")
        sys.exit(1)

    # ── Train ─────────────────────────────────────────────────────────────────
    best_path = train(
        pairs,
        epochs     = args.epochs,
        batch_size = args.batch_size,
        lr         = args.lr,
        val_split  = args.val_split,
        device     = device,
    )

    print(f"\n✅ Training complete!")
    print(f"   Model weights : {best_path}")
    print(f"   Charset       : {os.path.join(WEIGHTS_DIR, 'charset.json')}")


if __name__ == "__main__":
    main()
