"""
train_trocr_khatt.py
--------------------
Fine-tunes microsoft/trocr-base-handwritten on KHATT Arabic handwritten lines.

Why this beats CRNN+CTC:
  - Transformer encoder-decoder handles long Arabic line sequences natively
  - ViT encoder understands full-line context via self-attention
  - Pre-trained on handwritten English → Arabic adaptation is much faster
  - No CTC collapse / blank-token degeneration issues

Architecture:
  - Encoder: ViT-Base (86M params) — processes full image
  - Decoder: RoBERTa-like (247M params) — autoregressive Arabic generation
  - Total: ~334M params

KHATT note:
  The HuggingFace KHATT repo has a broken loading script (KHATT.py).
  This script uses the already-downloaded ZIPs in KHATT_data/ and reads
  .tif/.txt pairs directly — no datasets.load_dataset() needed.

VRAM budget (RTX 4050, 6.4 GB):
  - Model in fp16: ~670 MB
  - Gradient checkpointing: halves activation memory
  - Batch size 4, max sequence 128 → ~3 GB total  ← safe
  - Use AdamW + linear warmup (Seq2SeqTrainer)

Usage:
  python train_trocr_khatt.py                          # 30 epochs (default)
  python train_trocr_khatt.py --epochs 60 --batch 4
  python train_trocr_khatt.py --resume                 # continue previous run
"""

from __future__ import annotations

import os
import sys
import io
import json
import random
import argparse
from pathlib import Path
from typing import List, Tuple, Optional

import numpy as np
import torch
import cv2

# Force UTF-8 on Windows console
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
KHATT_DIR   = os.path.join(BASE_DIR, "KHATT_data")
OUTPUT_DIR  = os.path.join(BASE_DIR, "weights", "trocr_khatt")

MODEL_ID    = "microsoft/trocr-base-handwritten"

# ─────────────────────────────────────────────────────────────────────────────
# 1. KHATT data loader (uses already-downloaded .tif/.txt pairs)
# ─────────────────────────────────────────────────────────────────────────────

def collect_pairs(split_dir: str) -> List[Tuple[str, str]]:
    """
    Walk split_dir recursively.
    For each .txt, find the matching .tif with the same stem.
    Returns list of (image_path, label_text).
    """
    pairs: List[Tuple[str, str]] = []
    for txt in sorted(Path(split_dir).rglob("*.txt")):
        label = txt.read_bytes().decode("utf-8", errors="replace").strip()
        if not label:
            continue
        tif = txt.with_suffix(".tif")
        if tif.is_file():
            pairs.append((str(tif), label))
    return pairs


def load_khatt() -> Tuple[List, List]:
    train_dir = os.path.join(KHATT_DIR, "train")
    val_dir   = os.path.join(KHATT_DIR, "validation")

    if not os.path.isdir(train_dir):
        raise RuntimeError(
            f"KHATT train data not found at {train_dir}.\n"
            "Run train_khatt.py once first to download the dataset, or run:\n"
            "  python train_khatt.py --epochs 0  (download only)"
        )

    train_pairs = collect_pairs(train_dir)
    val_pairs   = collect_pairs(val_dir) if os.path.isdir(val_dir) else []

    print(f"[data] KHATT train : {len(train_pairs)} samples")
    print(f"[data] KHATT val   : {len(val_pairs)} samples")

    if not train_pairs:
        raise RuntimeError("No image-label pairs found. Check KHATT_data/train/ structure.")

    return train_pairs, val_pairs


# ─────────────────────────────────────────────────────────────────────────────
# 2. Dataset class
# ─────────────────────────────────────────────────────────────────────────────

class KHATTTrOCRDataset(torch.utils.data.Dataset):
    """
    Loads KHATT .tif images and prepares pixel_values + labels for TrOCR.
    """

    def __init__(self, pairs: List[Tuple[str, str]], processor,
                 augment: bool = False, max_label_len: int = 128):
        self.pairs         = pairs
        self.processor     = processor
        self.augment       = augment
        self.max_label_len = max_label_len

    def __len__(self) -> int:
        return len(self.pairs)

    def _load_image(self, path: str) -> np.ndarray:
        """Load .tif as RGB numpy array."""
        img = cv2.imread(path)
        if img is None:
            try:
                from PIL import Image as PILImage
                img = np.array(PILImage.open(path).convert("RGB"))
                return img
            except Exception:
                return np.ones((64, 384, 3), dtype=np.uint8) * 255
        return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    def _augment(self, img: np.ndarray) -> np.ndarray:
        """Mild augmentation that preserves Arabic stroke shapes."""
        if random.random() < 0.35:
            sigma = random.uniform(1.5, 5.0)
            img = np.clip(img + np.random.normal(0, sigma, img.shape), 0, 255).astype(np.uint8)
        if random.random() < 0.3:
            factor = random.uniform(0.80, 1.20)
            img = np.clip(img * factor, 0, 255).astype(np.uint8)
        if random.random() < 0.2:
            gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
            gray = (cv2.erode(gray, k) if random.random() < 0.5
                    else cv2.dilate(gray, k))
            img = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        return img

    def __getitem__(self, idx: int):
        img_path, label = self.pairs[idx]
        img = self._load_image(img_path)

        if self.augment:
            img = self._augment(img)

        # ViT processor: resize to 384×384, normalise
        from PIL import Image as PILImage
        pil_img = PILImage.fromarray(img)
        pixel_values = self.processor(images=pil_img, return_tensors="pt").pixel_values.squeeze(0)

        # Tokenise label (cap at max_label_len to avoid OOM)
        labels = self.processor.tokenizer(
            label,
            padding="max_length",
            max_length=self.max_label_len,
            truncation=True,
            return_tensors="pt",
        ).input_ids.squeeze(0)

        # Replace padding token id with -100 so CrossEntropy ignores them
        labels[labels == self.processor.tokenizer.pad_token_id] = -100

        return {"pixel_values": pixel_values, "labels": labels}


# ─────────────────────────────────────────────────────────────────────────────
# 3. CER metric
# ─────────────────────────────────────────────────────────────────────────────

def _edit(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for c1 in a:
        curr = [prev[0] + 1]
        for j, c2 in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[-1] + 1, prev[j] + (c1 != c2)))
        prev = curr
    return prev[-1]


def compute_cer(pred: str, target: str) -> float:
    if not target:
        return 0.0 if not pred else 1.0
    return _edit(pred, target) / len(target)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Training loop (manual — no Trainer, fits 6.4GB VRAM precisely)
# ─────────────────────────────────────────────────────────────────────────────

def train(
    train_pairs:    List[Tuple],
    val_pairs:      List[Tuple],
    epochs:         int,
    batch_size:     int,
    lr:             float,
    device:         str,
    resume:         bool,
    max_label_len:  int,
    val_every:      int,
    patience:       int,
):
    from transformers import TrOCRProcessor, VisionEncoderDecoderModel
    from torch.optim import AdamW
    from torch.optim.lr_scheduler import OneCycleLR

    print(f"\n[init] Loading TrOCR processor and model from {MODEL_ID} ...")
    processor = TrOCRProcessor.from_pretrained(MODEL_ID, use_fast=False)
    model     = VisionEncoderDecoderModel.from_pretrained(MODEL_ID)

    # ── Configure decoder for generation ────────────────────────────────────
    model.config.decoder_start_token_id = processor.tokenizer.cls_token_id
    model.config.pad_token_id           = processor.tokenizer.pad_token_id
    model.config.vocab_size             = model.config.decoder.vocab_size

    # Gradient checkpointing to save VRAM
    model.gradient_checkpointing_enable()

    # Resume from previous TrOCR checkpoint if present
    resume_path = os.path.join(OUTPUT_DIR, "best_trocr.pth")
    start_epoch = 1
    best_cer    = float("inf")
    best_loss   = float("inf")

    if resume and os.path.isfile(resume_path):
        print(f"[init] Resuming from {resume_path}")
        ckpt = torch.load(resume_path, map_location="cpu", weights_only=False)
        model.load_state_dict(ckpt["model_state"])
        start_epoch = ckpt.get("epoch", 0) + 1
        best_cer    = ckpt.get("val_cer", float("inf"))
        best_loss   = ckpt.get("val_loss", float("inf"))
        print(f"[init] Resumed from epoch {start_epoch - 1}, best CER: {best_cer:.2%}")

    model = model.to(device)

    # fp16 via autocast (keeps params in fp32, only activations are cast)
    # This is the correct pattern for transformer fine-tuning on limited VRAM
    use_fp16 = (device == "cuda")
    if use_fp16:
        print("[init] Using autocast fp16 (activations only — params stay in fp32)")

    print(f"[init] Model params: {sum(p.numel() for p in model.parameters())/1e6:.0f}M")
    if device == "cuda":
        print(f"[init] GPU: {torch.cuda.get_device_name(0)} | "
              f"VRAM: {torch.cuda.get_device_properties(0).total_memory/1e9:.1f} GB")

    # ── Datasets ─────────────────────────────────────────────────────────────
    train_ds = KHATTTrOCRDataset(train_pairs, processor, augment=True,  max_label_len=max_label_len)
    val_ds   = KHATTTrOCRDataset(val_pairs,   processor, augment=False, max_label_len=max_label_len)

    train_dl = torch.utils.data.DataLoader(
        train_ds, batch_size=batch_size, shuffle=True, num_workers=0,
        pin_memory=(device == "cuda"),
    )
    val_dl   = torch.utils.data.DataLoader(
        val_ds, batch_size=batch_size, shuffle=False, num_workers=0,
        pin_memory=(device == "cuda"),
    )

    # ── Optimizer + scheduler ────────────────────────────────────────────────
    # Only fine-tune decoder initially; unfreeze encoder after 5 epochs
    for p in model.encoder.parameters():
        p.requires_grad = False

    optimizer = AdamW(
        filter(lambda p: p.requires_grad, model.parameters()),
        lr=lr, weight_decay=0.01,
    )
    steps_per_epoch = max(len(train_dl), 1)
    total_steps     = steps_per_epoch * epochs
    scheduler       = OneCycleLR(
        optimizer, max_lr=lr,
        total_steps=total_steps,
        pct_start=0.1,        # 10% warmup
        anneal_strategy="cos",
    )

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    scaler = torch.amp.GradScaler("cuda") if use_fp16 else None

    history = []
    no_improve = 0
    ENCODER_UNFREEZE_EPOCH = 6  # unfreeze ViT encoder after 5 epochs of decoder warmup

    print(f"\n[train] Epochs: {start_epoch}–{start_epoch + epochs - 1} | "
          f"Batch: {batch_size} | LR: {lr} | Val every: {val_every} epochs")
    print(f"[train] Encoder frozen until epoch {ENCODER_UNFREEZE_EPOCH}")
    print("-" * 76)
    print(f"  {'Ep':>4}  {'TrnLoss':>9}  {'ValLoss':>9}  {'CER':>7}  "
          f"{'#ValSamples':>11}  {'Time':>6}")
    print("-" * 76)

    import time

    for epoch in range(start_epoch, start_epoch + epochs):
        t0 = time.time()

        # Unfreeze encoder after warmup
        if epoch == ENCODER_UNFREEZE_EPOCH:
            for p in model.encoder.parameters():
                p.requires_grad = True
            # Rebuild optimizer to include encoder params at lower LR
            optimizer = AdamW([
                {"params": model.encoder.parameters(), "lr": lr * 0.1},
                {"params": model.decoder.parameters(), "lr": lr},
            ], weight_decay=0.01)
            # Reset scheduler for remaining epochs
            remaining = start_epoch + epochs - epoch
            scheduler = OneCycleLR(
                optimizer, max_lr=[lr * 0.1, lr],
                total_steps=steps_per_epoch * remaining,
                pct_start=0.05,
                anneal_strategy="cos",
            )
            if scaler:
                scaler = torch.amp.GradScaler("cuda")
            print(f"  [epoch {epoch}] Encoder unfrozen — LR: encoder={lr*0.1:.1e}, decoder={lr:.1e}")

        # ── Train ─────────────────────────────────────────────────────────────
        model.train()
        trn_loss, n_batches = 0.0, 0

        for batch in train_dl:
            pixel_values = batch["pixel_values"].to(device)
            labels       = batch["labels"].to(device)

            optimizer.zero_grad(set_to_none=True)

            if scaler:
                with torch.amp.autocast("cuda"):
                    outputs = model(pixel_values=pixel_values, labels=labels)
                    loss    = outputs.loss
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
            else:
                outputs = model(pixel_values=pixel_values, labels=labels)
                loss    = outputs.loss
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()

            scheduler.step()
            trn_loss += loss.item()
            n_batches += 1

        avg_trn = trn_loss / max(n_batches, 1)

        # ── Validate ──────────────────────────────────────────────────────────
        avg_val  = float("nan")
        avg_cer  = float("nan")
        n_val    = 0

        if epoch % val_every == 0 or epoch == start_epoch + epochs - 1:
            model.eval()
            val_loss, val_batches = 0.0, 0
            preds, gts = [], []

            with torch.no_grad():
                for batch in val_dl:
                    pixel_values = batch["pixel_values"].to(device)
                    labels_val   = batch["labels"].to(device)

                    # Forward for loss
                    if scaler:
                        with torch.amp.autocast("cuda"):
                            outputs = model(pixel_values=pixel_values, labels=labels_val)
                    else:
                        outputs = model(pixel_values=pixel_values, labels=labels_val)
                    val_loss += outputs.loss.item()
                    val_batches += 1

                    # Generate predictions (greedy, capped at max_label_len)
                    pixel_values_gen = pixel_values
                    generated = model.generate(
                        pixel_values_gen,
                        max_new_tokens=max_label_len,
                        num_beams=1,      # greedy for speed
                    )
                    decoded = processor.batch_decode(generated, skip_special_tokens=True)
                    preds.extend(decoded)

                    # Recover ground truth from labels (-100 are padding)
                    for row in labels_val.cpu().numpy():
                        row_clean = [t for t in row if t != -100]
                        gts.append(processor.tokenizer.decode(row_clean, skip_special_tokens=True))

            avg_val = val_loss / max(val_batches, 1)
            avg_cer = float(np.mean([compute_cer(p, g) for p, g in zip(preds, gts)]))
            n_val   = len(preds)

            improved = avg_val < best_loss
            if improved:
                best_loss  = avg_val
                best_cer   = avg_cer
                no_improve = 0
                torch.save({
                    "epoch":       epoch,
                    "model_state": model.state_dict(),
                    "val_loss":    avg_val,
                    "val_cer":     avg_cer,
                    "num_classes": processor.tokenizer.vocab_size,
                }, resume_path)
                marker = " *"
            else:
                no_improve += 1
                marker = ""

            # Sample predictions every val_every epochs
            print(f"  {epoch:4d}  {avg_trn:9.4f}  {avg_val:9.4f}  {avg_cer:6.2%}  "
                  f"{n_val:11d}  {time.time()-t0:5.1f}s{marker}")
            if preds:
                print("       --- Samples ---")
                for p, g in zip(preds[:2], gts[:2]):
                    print(f"       GT:   {g[:70]}")
                    print(f"       Pred: {p[:70]}")
                    print(f"       CER:  {compute_cer(p, g):.2%}")
        else:
            print(f"  {epoch:4d}  {avg_trn:9.4f}  {'—':>9}  {'—':>6}  "
                  f"{'—':>11}  {time.time()-t0:5.1f}s")

        history.append({
            "epoch": epoch,
            "train_loss": round(avg_trn, 5),
            "val_loss":   None if np.isnan(avg_val) else round(avg_val, 5),
            "val_cer":    None if np.isnan(avg_cer) else round(avg_cer, 4),
        })

        if no_improve >= patience and not np.isnan(avg_cer):
            print(f"\n[train] Early stopping at epoch {epoch} "
                  f"(no improvement for {patience} val checks)")
            break

    # ── Save report ───────────────────────────────────────────────────────────
    report = {
        "model":         MODEL_ID,
        "dataset":       "KHATT",
        "train_samples": len(train_pairs),
        "val_samples":   len(val_pairs),
        "best_val_cer":  round(best_cer, 4),
        "best_val_loss": round(best_loss, 5),
        "history":       history,
    }
    report_path = os.path.join(OUTPUT_DIR, "trocr_training_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(f"\n{'='*76}")
    print(f"  TrOCR fine-tuning complete!")
    print(f"  Best val CER : {best_cer:.2%}")
    print(f"  Best val loss: {best_loss:.4f}")
    print(f"  Checkpoint   : {resume_path}")
    print(f"  Report       : {report_path}")
    if best_cer < 0.50:
        print(f"  ✅ CER < 50% — TrOCR is ready to replace EasyOCR in the pipeline")
    else:
        print(f"  ⚠️  CER ≥ 50% — run more epochs; EasyOCR stays as primary")
    print(f"{'='*76}\n")

    return resume_path


# ─────────────────────────────────────────────────────────────────────────────
# 5. CLI
# ─────────────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="Fine-tune TrOCR on KHATT Arabic handwriting"
    )
    ap.add_argument("--epochs",       type=int,   default=30,  help="Epochs to train (default: 30)")
    ap.add_argument("--batch",        type=int,   default=4,   help="Batch size (default: 4; keep ≤8 for 6GB VRAM)")
    ap.add_argument("--lr",           type=float, default=5e-5,help="Peak learning rate (default: 5e-5)")
    ap.add_argument("--max-len",      type=int,   default=128, help="Max label token length (default: 128)")
    ap.add_argument("--val-every",    type=int,   default=5,   help="Run validation every N epochs (default: 5)")
    ap.add_argument("--patience",     type=int,   default=5,   help="Early stop after N failed val checks (default: 5)")
    ap.add_argument("--resume",       action="store_true", help="Resume from previous TrOCR checkpoint")
    ap.add_argument("--cpu",          action="store_true", help="Force CPU (very slow)")
    args = ap.parse_args()

    device = "cpu" if args.cpu else ("cuda" if torch.cuda.is_available() else "cpu")

    print(f"\n{'='*76}")
    print(f"  TrOCR × KHATT — Arabic Handwriting Fine-tuning")
    print(f"  Base model : {MODEL_ID}")
    print(f"  Device     : {device}")
    print(f"  Epochs     : {args.epochs}  |  Batch: {args.batch}  |  LR: {args.lr}")
    print(f"{'='*76}\n")

    if device == "cpu":
        print("[warn] GPU not available — training on CPU will be extremely slow.\n")

    train_pairs, val_pairs = load_khatt()

    train(
        train_pairs   = train_pairs,
        val_pairs     = val_pairs,
        epochs        = args.epochs,
        batch_size    = args.batch,
        lr            = args.lr,
        device        = device,
        resume        = args.resume,
        max_label_len = args.max_len,
        val_every     = args.val_every,
        patience      = args.patience,
    )


if __name__ == "__main__":
    main()
