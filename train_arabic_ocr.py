"""
train_arabic_ocr.py
--------------------
Fine-tunes a CRNN on the Arabic OCR dataset with:
  - Proper train/val/test epoch splits
  - GPU (CUDA) training with mixed precision
  - Detailed per-epoch metrics (loss, CER, WER)
  - Architecture summary
  - Training insights report saved to weights/arabic_ocr/training_report.json

Usage:
  python train_arabic_ocr.py --data "D:\\InsurTech hackathon\\Arabic OCR" --epochs 30 --batch-size 64
  python train_arabic_ocr.py --data "..." --epoch-shards 8 --curriculum --shard-mode cumulative
  python train_arabic_ocr.py --data "..." --epoch-shards 8 --shard-mode cycle   # one shard/epoch (needs many epochs)
  python train_arabic_ocr.py --data "..." --epoch-shards 0                      # full train every epoch
"""

import os
import sys
import argparse
import glob
import json
import csv
import random
import time
import math
from pathlib import Path
from typing import List, Tuple, Dict, Optional
from functools import partial
from collections import defaultdict

import numpy as np
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader, Subset
from torch.amp import autocast, GradScaler
import cv2

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_DIR = os.path.join(BASE_DIR, "weights", "arabic_ocr")

# ---------------------------------------------------------------------------
# Step 1: Discover image-label pairs
# ---------------------------------------------------------------------------
def discover_pairs(dataset_root: str) -> List[Tuple[str, str]]:
    """Parse crops_and_labels.csv from the Arabic OCR dataset."""
    print(f"[dataset] Scanning: {dataset_root}")
    pairs: List[Tuple[str, str]] = []

    csv_file = os.path.join(dataset_root, "crop_labels", "labels", "crops_and_labels.csv")
    if os.path.isfile(csv_file):
        print(f"  [+] Found crops_and_labels.csv")
        with open(csv_file, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                crop_path_raw = row.get("crop_path", "").strip()
                label_text = row.get("label_text", "").strip()
                if crop_path_raw and label_text and "img_proc" in crop_path_raw:
                    rel_path = crop_path_raw.split("img_proc")[-1].lstrip("\\/")
                    full_path = os.path.join(dataset_root, "crop_labels", "img_proc", rel_path)
                    if os.path.isfile(full_path):
                        pairs.append((full_path, label_text))
        if pairs:
            print(f"  [+] {len(pairs)} valid pairs extracted")
            return pairs

    # Fallback: general CSV search
    for cfile in glob.glob(os.path.join(dataset_root, "**", "*.csv"), recursive=True):
        if cfile == csv_file:
            continue
        try:
            with open(cfile, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            if not rows:
                continue
            img_col = next((c for c in rows[0] if any(k in c.lower() for k in ["image", "file", "path"])), None)
            lbl_col = next((c for c in rows[0] if any(k in c.lower() for k in ["label", "text", "word"])), None)
            if img_col and lbl_col:
                base = os.path.dirname(cfile)
                for row in rows:
                    img = row[img_col].strip()
                    lbl = row[lbl_col].strip()
                    full = img if os.path.isabs(img) else os.path.join(base, img)
                    if os.path.isfile(full) and lbl:
                        pairs.append((full, lbl))
                if pairs:
                    return pairs
        except Exception:
            pass
    return pairs


# ---------------------------------------------------------------------------
# Step 2: Split dataset into train / val / test
# ---------------------------------------------------------------------------
def split_dataset(pairs: List[Tuple[str, str]],
                  val_ratio: float = 0.1,
                  test_ratio: float = 0.05,
                  seed: int = 42) -> Tuple[List, List, List]:
    """
    Deterministic 3-way split so results are reproducible.
    Default: 85% train, 10% val, 5% test
    """
    rng = random.Random(seed)
    indices = list(range(len(pairs)))
    rng.shuffle(indices)

    n_test = max(1, int(len(pairs) * test_ratio))
    n_val  = max(1, int(len(pairs) * val_ratio))

    test_pairs = [pairs[i] for i in indices[:n_test]]
    val_pairs  = [pairs[i] for i in indices[n_test:n_test + n_val]]
    train_pairs = [pairs[i] for i in indices[n_test + n_val:]]

    print(f"[split] Train: {len(train_pairs)} | Val: {len(val_pairs)} | Test: {len(test_pairs)}")
    return train_pairs, val_pairs, test_pairs


# ---------------------------------------------------------------------------
# Step 2b: Divide training set into epoch shards (staged learning)
# ---------------------------------------------------------------------------
def build_epoch_shards(
    train_pairs: List[Tuple[str, str]],
    num_shards: int,
    seed: int = 42,
    curriculum_by_length: bool = False,
) -> List[List[Tuple[str, str]]]:
    """
    Partition the training list into `num_shards` disjoint subsets.

    Each training epoch uses one shard (cycled: epoch e -> shard (e-1) % num_shards).
    This reduces noise per step and repeats the full train set every `num_shards` epochs.

    If curriculum_by_length is True, pairs are sorted by label length (short → long)
    before contiguous chunking, so early shards favour shorter/easier strings.
    """
    if num_shards < 2:
        raise ValueError("num_shards must be >= 2 for sharded epoch training")

    pairs = list(train_pairs)
    if curriculum_by_length:
        pairs.sort(key=lambda x: len(x[1]))
        print(f"[shards] Curriculum: ordered by label length (short -> long), "
              f"{len(pairs)} train samples -> {num_shards} shards")
    else:
        rng = random.Random(seed)
        rng.shuffle(pairs)
        print(f"[shards] Shuffled (seed={seed}), {len(pairs)} train samples -> {num_shards} shards")

    n = len(pairs)
    shard_size = math.ceil(n / num_shards)
    shards: List[List[Tuple[str, str]]] = []
    for i in range(num_shards):
        start = i * shard_size
        end = min(start + shard_size, n)
        if start < n:
            shards.append(pairs[start:end])
    counts = [len(s) for s in shards]
    print(f"[shards] Samples per shard: min={min(counts)}, max={max(counts)}, "
          f"mean={sum(counts)/len(counts):.0f}")
    return shards


# ---------------------------------------------------------------------------
# Step 3: Dataset class with augmentation
# ---------------------------------------------------------------------------
class ArabicOCRDataset(Dataset):
    """Image -> text dataset. Images resized to (64, 256) for better accuracy."""
    TARGET_H = 64
    TARGET_W = 256

    def __init__(self, pairs: List[Tuple[str, str]], augment: bool = False):
        self.pairs   = pairs
        self.augment = augment

    def __len__(self):
        return len(self.pairs)

    def _preprocess(self, img_path: str) -> np.ndarray:
        img = cv2.imread(img_path)
        if img is None:
            img = np.zeros((self.TARGET_H, self.TARGET_W, 3), dtype=np.uint8)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        new_w = int(w * self.TARGET_H / max(h, 1))
        new_w = max(1, min(new_w, self.TARGET_W))
        resized = cv2.resize(gray, (new_w, self.TARGET_H))
        canvas = np.zeros((self.TARGET_H, self.TARGET_W), dtype=np.uint8)
        canvas[:, :new_w] = resized

        if self.augment:
            if random.random() < 0.3:
                canvas = cv2.GaussianBlur(canvas, (3, 3), 0)
            if random.random() < 0.3:
                noise = np.random.randint(-15, 15, canvas.shape, dtype=np.int16)
                canvas = np.clip(canvas.astype(np.int16) + noise, 0, 255).astype(np.uint8)
            if random.random() < 0.2:
                # Random brightness
                factor = random.uniform(0.7, 1.3)
                canvas = np.clip(canvas.astype(np.float32) * factor, 0, 255).astype(np.uint8)
            if random.random() < 0.15:
                # Random erosion/dilation
                k = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
                if random.random() < 0.5:
                    canvas = cv2.erode(canvas, k, iterations=1)
                else:
                    canvas = cv2.dilate(canvas, k, iterations=1)

        arr = canvas.astype(np.float32) / 255.0
        return arr[np.newaxis, :, :]  # (1, H, W)

    def __getitem__(self, idx):
        img_path, label = self.pairs[idx]
        img = self._preprocess(img_path)
        return torch.tensor(img, dtype=torch.float32), label


# ---------------------------------------------------------------------------
# Step 4: Improved CRNN architecture
# ---------------------------------------------------------------------------
class ArabicCRNN(nn.Module):
    """
    CRNN for Arabic OCR: CNN (feature extractor) -> BiLSTM -> CTC output

    Architecture:
      Input:  (B, 1, 64, 256)
      CNN:    7 conv layers with BN + MaxPool -> (B, 512, 1, W')
      RNN:    2-layer BiLSTM (512 hidden)
      FC:     Linear -> num_classes
      Output: log_softmax for CTC loss
    """
    def __init__(self, num_classes: int, rnn_hidden: int = 256, rnn_layers: int = 2,
                 dropout: float = 0.3):
        super().__init__()
        self.rnn_hidden = rnn_hidden
        self.rnn_layers = rnn_layers

        # CNN backbone - handles 64x256 input
        self.cnn = nn.Sequential(
            # Block 1: 64x256 -> 32x128
            nn.Conv2d(1, 64, 3, padding=1), nn.BatchNorm2d(64), nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            # Block 2: 32x128 -> 16x64
            nn.Conv2d(64, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(inplace=True),
            nn.MaxPool2d(2, 2),
            # Block 3: 16x64 -> 8x64
            nn.Conv2d(128, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(inplace=True),
            nn.Conv2d(256, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(inplace=True),
            nn.MaxPool2d((2, 1)),
            # Block 4: 8x64 -> 4x64
            nn.Conv2d(256, 512, 3, padding=1), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
            nn.Dropout2d(dropout),
            nn.MaxPool2d((2, 1)),
            # Block 5: 4x64 -> 2x64
            nn.Conv2d(512, 512, 3, padding=1), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
            nn.MaxPool2d((2, 1)),
            # Block 6: 2x64 -> 1x64
            nn.Conv2d(512, 512, (2, 1)), nn.BatchNorm2d(512), nn.ReLU(inplace=True),
        )

        # BiLSTM
        self.rnn = nn.LSTM(
            input_size=512,
            hidden_size=rnn_hidden,
            num_layers=rnn_layers,
            bidirectional=True,
            batch_first=True,
            dropout=dropout if rnn_layers > 1 else 0,
        )
        self.dropout = nn.Dropout(dropout)
        self.fc = nn.Linear(rnn_hidden * 2, num_classes)

    def forward(self, x):
        features = self.cnn(x)               # (B, 512, 1, W')
        b, c, h, w = features.size()
        features = features.squeeze(2)       # (B, 512, W')
        features = features.permute(0, 2, 1) # (B, W', 512)
        output, _ = self.rnn(features)       # (B, W', 512)
        output = self.dropout(output)
        output = self.fc(output)             # (B, W', num_classes)
        return output.log_softmax(2)

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


# ---------------------------------------------------------------------------
# Step 5: Character set
# ---------------------------------------------------------------------------
ARABIC_CHARS = (
    "ابتثجحخدذرزسشصضطظعغفقكلمنهوي"
    "أإآءةؤئى"
    "0123456789"
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
    " /-:.,"
)
BLANK_IDX = 0


def build_charset(pairs: List[Tuple]) -> Tuple[list, dict]:
    chars = set()
    for _, label in pairs:
        chars.update(label)
    chars.update(ARABIC_CHARS)
    char_list = ['<BLANK>'] + sorted(chars)
    char_to_idx = {c: i for i, c in enumerate(char_list)}
    return char_list, char_to_idx


def encode_label(label: str, char_to_idx: dict) -> List[int]:
    return [char_to_idx.get(c, BLANK_IDX) for c in label if c in char_to_idx]


def decode_prediction(pred_indices: List[int], char_list: list) -> str:
    """CTC greedy decode: collapse repeats, remove blanks."""
    result = []
    prev = BLANK_IDX
    for idx in pred_indices:
        if idx != prev and idx != BLANK_IDX:
            if idx < len(char_list):
                result.append(char_list[idx])
        prev = idx
    return ''.join(result)


def collate_fn(batch, char_to_idx: dict):
    images, labels = zip(*batch)
    images  = torch.stack(images)
    encoded = [torch.tensor(encode_label(l, char_to_idx), dtype=torch.long) for l in labels]
    lengths = torch.tensor([len(e) for e in encoded], dtype=torch.long)
    targets = torch.cat(encoded) if encoded else torch.tensor([], dtype=torch.long)
    return images, targets, lengths, labels


# ---------------------------------------------------------------------------
# Step 6: Metrics (CER, WER)
# ---------------------------------------------------------------------------
def levenshtein_distance(s1: str, s2: str) -> int:
    if len(s1) < len(s2):
        return levenshtein_distance(s2, s1)
    if len(s2) == 0:
        return len(s1)
    prev_row = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1):
        curr_row = [i + 1]
        for j, c2 in enumerate(s2):
            insertions = prev_row[j + 1] + 1
            deletions = curr_row[j] + 1
            substitutions = prev_row[j] + (c1 != c2)
            curr_row.append(min(insertions, deletions, substitutions))
        prev_row = curr_row
    return prev_row[-1]


def compute_cer(pred: str, target: str) -> float:
    """Character Error Rate."""
    if len(target) == 0:
        return 0.0 if len(pred) == 0 else 1.0
    return levenshtein_distance(pred, target) / len(target)


def compute_wer(pred: str, target: str) -> float:
    """Word Error Rate."""
    pred_words = pred.split()
    target_words = target.split()
    if len(target_words) == 0:
        return 0.0 if len(pred_words) == 0 else 1.0
    return levenshtein_distance(' '.join(pred_words), ' '.join(target_words)) / len(' '.join(target_words))


# ---------------------------------------------------------------------------
# Step 7: Training loop with GPU + metrics + insights
# ---------------------------------------------------------------------------
def print_model_summary(model: ArabicCRNN, num_classes: int, device: str, use_amp: bool = False):
    """Print architecture summary."""
    print("\n" + "=" * 65)
    print("  MODEL ARCHITECTURE SUMMARY")
    print("=" * 65)
    print(f"  Model:         ArabicCRNN (CNN + BiLSTM + CTC)")
    print(f"  Input size:    (B, 1, 64, 256)  -- grayscale crops")
    print(f"  CNN backbone:  7 conv layers, BN, MaxPool")
    print(f"  RNN:           {model.rnn_layers}-layer BiLSTM, hidden={model.rnn_hidden}")
    print(f"  Output:        {num_classes} classes (charset + blank)")
    print(f"  Loss:          CTCLoss (blank_idx=0, zero_infinity=True)")
    print(f"  Parameters:    {model.count_parameters():,} trainable")
    print(f"  Device:        {device}")
    if device == 'cuda':
        print(f"  GPU:           {torch.cuda.get_device_name(0)}")
        vram = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        print(f"  VRAM:          {vram:.1f} GB")
        mp = "Enabled (float16 autocast)" if use_amp else "Disabled (full float32)"
        print(f"  Mixed prec.:   {mp}")
    print("=" * 65)


def train_arabic_ocr(train_pairs: List[Tuple],
                     val_pairs: List[Tuple],
                     test_pairs: List[Tuple],
                     epochs: int = 30,
                     batch_size: int = 64,
                     lr: float = 3e-4,
                     device: str = 'cpu',
                     epoch_shards: int = 0,
                     curriculum: bool = False,
                     shard_seed: int = 42,
                     use_amp: bool = False,
                     shard_mode: str = "cumulative") -> str:

    # Build charset from ALL data (train+val+test)
    all_pairs = train_pairs + val_pairs + test_pairs
    print(f"\n[train] Building charset from {len(all_pairs)} total samples...")
    char_list, char_to_idx = build_charset(all_pairs)
    num_classes = len(char_list)
    print(f"[train] Charset: {num_classes} characters")

    # Save charset
    os.makedirs(WEIGHTS_DIR, exist_ok=True)
    with open(os.path.join(WEIGHTS_DIR, "charset.json"), "w", encoding="utf-8") as f:
        json.dump(char_list, f, ensure_ascii=False)

    # DataLoaders
    collate = partial(collate_fn, char_to_idx=char_to_idx)
    pin = (device == 'cuda')

    val_ds = ArabicOCRDataset(val_pairs, augment=False)
    val_dl = DataLoader(val_ds, batch_size=batch_size, shuffle=False,
                        collate_fn=collate, num_workers=0, pin_memory=pin)

    use_shards = epoch_shards >= 2
    train_shards: Optional[List[List[Tuple[str, str]]]] = None
    if use_shards:
        train_shards = build_epoch_shards(
            train_pairs, num_shards=epoch_shards,
            seed=shard_seed, curriculum_by_length=curriculum,
        )
        if shard_mode == "cycle":
            print(f"[train] Epoch data: shard CYCLING - one shard per epoch, "
                  f"full coverage every {len(train_shards)} epochs (~{len(train_pairs) // epoch_shards} samples/epoch)")
        else:
            print(f"[train] Epoch data: shard CUMULATIVE - epoch k uses shards 0..k-1; "
                  f"epoch {len(train_shards)}+ uses full train set ({len(train_pairs)} samples)")
    else:
        print(f"[train] Epoch data: full training set each epoch ({len(train_pairs)} samples)")

    # Model
    model = ArabicCRNN(num_classes, rnn_hidden=256, rnn_layers=2, dropout=0.3).to(device)

    criterion = nn.CTCLoss(blank=BLANK_IDX, zero_infinity=True)
    optimizer = optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = optim.lr_scheduler.CosineAnnealingWarmRestarts(optimizer, T_0=10, T_mult=2)

    # Mixed precision (GPU only): CTC+BiLSTM often collapses to all-blank under autocast
    use_amp = (device == 'cuda') and use_amp
    scaler = GradScaler('cuda') if use_amp else None
    if device == 'cuda' and not use_amp:
        print("[train] Training in full float32 (default). Pass --amp to try mixed precision.")

    print_model_summary(model, num_classes, device, use_amp=use_amp)

    best_val_loss = float('inf')
    best_val_cer  = float('inf')
    best_epoch    = 0
    patience_count = 0
    patience = 20  # early stop if CER doesn't improve for 20 epochs
    best_path     = os.path.join(WEIGHTS_DIR, "best_arabic_ocr.pth")

    # History for reporting
    history = {
        'epochs': [],
        'train_loss': [],
        'val_loss': [],
        'val_cer': [],
        'val_wer': [],
        'lr': [],
        'epoch_time_sec': [],
        'train_samples_this_epoch': [],
        'shard_index': [],
    }

    if use_shards and train_shards is not None:
        avg_shard = sum(len(s) for s in train_shards) / len(train_shards)
        est_steps = int(max(1, avg_shard // batch_size))
    else:
        est_steps = max(1, len(train_pairs) // batch_size)
    total_steps = est_steps * epochs
    print(f"\n[train] {epochs} epochs (~{est_steps} steps/epoch when sharded) ~ {total_steps} gradient steps")
    print(f"[train] Batch size: {batch_size} | LR: {lr} | Optimizer: AdamW")
    print(f"[train] Scheduler: CosineAnnealingWarmRestarts (T0=10)")
    print("-" * 65)
    print(f"  {'Epoch':>5}  {'TrnLoss':>9}  {'ValLoss':>9}  {'CER':>7}  {'WER':>7}  {'LR':>10}  {'Time':>6}")
    print("-" * 65)

    for epoch in range(1, epochs + 1):
        t0 = time.time()

        if use_shards and train_shards is not None:
            if shard_mode == "cycle":
                si = (epoch - 1) % len(train_shards)
                epoch_train = train_shards[si]
            else:
                if epoch <= len(train_shards):
                    epoch_train = []
                    for j in range(epoch):
                        epoch_train.extend(train_shards[j])
                    si = epoch - 1
                else:
                    epoch_train = list(train_pairs)
                    si = -2
            drop_last = len(epoch_train) >= batch_size * 2
            trn_ds_ep = ArabicOCRDataset(epoch_train, augment=True)
            trn_dl = DataLoader(
                trn_ds_ep, batch_size=batch_size, shuffle=True,
                collate_fn=collate, num_workers=0, drop_last=drop_last, pin_memory=pin,
            )
        else:
            trn_ds_ep = ArabicOCRDataset(train_pairs, augment=True)
            trn_dl = DataLoader(
                trn_ds_ep, batch_size=batch_size, shuffle=True,
                collate_fn=collate, num_workers=0, drop_last=True, pin_memory=pin,
            )
            si = -1

        # ---- TRAIN ----
        model.train()
        trn_loss = 0.0
        n_batches = 0

        for imgs, targets, lengths, _ in trn_dl:
            imgs = imgs.to(device, non_blocking=True)
            targets = targets.to(device, non_blocking=True)

            optimizer.zero_grad(set_to_none=True)

            if use_amp:
                # CTC in float16 is unstable; keep forward in autocast, loss in FP32
                with autocast('cuda'):
                    out = model(imgs)
                out_t = out.float().permute(1, 0, 2)
                T = out_t.size(0)
                in_len = torch.full((imgs.size(0),), T, dtype=torch.long, device=device)
                loss = criterion(out_t, targets, in_len, lengths.to(device))
                scaler.scale(loss).backward()
                scaler.unscale_(optimizer)
                nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                scaler.step(optimizer)
                scaler.update()
            else:
                out = model(imgs)
                out_t = out.permute(1, 0, 2)
                T = out_t.size(0)
                in_len = torch.full((imgs.size(0),), T, dtype=torch.long, device=device)
                loss = criterion(out_t, targets, in_len, lengths.to(device))
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                optimizer.step()

            trn_loss += loss.item()
            n_batches += 1

        if n_batches == 0:
            print(f"  [WARN] Epoch {epoch}: no training batches (shard too small vs batch_size?). Skipping.")
            continue

        scheduler.step()
        avg_trn_loss = trn_loss / max(n_batches, 1)

        # ---- VALIDATE with CER/WER ----
        model.eval()
        val_loss = 0.0
        val_batches = 0
        all_preds = []
        all_targets = []

        with torch.no_grad():
            for imgs, targets, lengths, raw_labels in val_dl:
                imgs = imgs.to(device, non_blocking=True)
                targets_dev = targets.to(device, non_blocking=True)

                if use_amp:
                    with autocast('cuda'):
                        out = model(imgs)
                else:
                    out = model(imgs)

                out_f = out.float()
                out_t = out_f.permute(1, 0, 2)
                T = out_t.size(0)
                in_len = torch.full((imgs.size(0),), T, dtype=torch.long, device=device)
                loss = criterion(out_t, targets_dev, in_len, lengths.to(device))
                val_loss += loss.item()
                val_batches += 1

                # Decode predictions for CER/WER
                pred_indices = out_f.argmax(dim=2).cpu().numpy()  # (B, T)
                for i, pred_seq in enumerate(pred_indices):
                    pred_text = decode_prediction(pred_seq.tolist(), char_list)
                    all_preds.append(pred_text)
                    if i < len(raw_labels):
                        all_targets.append(raw_labels[i])

        avg_val_loss = val_loss / max(val_batches, 1)

        # Compute CER and WER
        cer_scores = [compute_cer(p, t) for p, t in zip(all_preds, all_targets)]
        wer_scores = [compute_wer(p, t) for p, t in zip(all_preds, all_targets)]
        avg_cer = np.mean(cer_scores) if cer_scores else 1.0
        avg_wer = np.mean(wer_scores) if wer_scores else 1.0

        current_lr = optimizer.param_groups[0]['lr']
        elapsed = time.time() - t0

        # Log history
        history['epochs'].append(epoch)
        history['train_loss'].append(round(avg_trn_loss, 6))
        history['val_loss'].append(round(avg_val_loss, 6))
        history['val_cer'].append(round(float(avg_cer), 4))
        history['val_wer'].append(round(float(avg_wer), 4))
        history['lr'].append(round(current_lr, 8))
        history['epoch_time_sec'].append(round(elapsed, 1))
        history['train_samples_this_epoch'].append(len(trn_ds_ep))
        history['shard_index'].append(si)

        # Print epoch summary
        marker = ""
        if avg_val_loss < best_val_loss:
            best_val_loss = avg_val_loss
            best_val_cer  = float(avg_cer)
            best_epoch    = epoch
            torch.save({
                'epoch':      epoch,
                'state_dict': model.state_dict(),
                'char_list':  char_list,
                'val_loss':   avg_val_loss,
                'val_cer':    float(avg_cer),
                'val_wer':    float(avg_wer),
                'num_classes': num_classes,
            }, best_path)
            marker = " *"

        if si == -2:
            shard_note = "  [full train]"
        elif si >= 0:
            shard_note = f"  [shard {si}]" if shard_mode == "cycle" else f"  [shards 0..{si}]"
        else:
            shard_note = ""
        print(f"  {epoch:5d}  {avg_trn_loss:9.4f}  {avg_val_loss:9.4f}  "
              f"{avg_cer:6.2%}  {avg_wer:6.2%}  {current_lr:10.2e}  {elapsed:5.1f}s{marker}{shard_note}")

        # Show sample predictions every 5 epochs
        if epoch % 5 == 0 and all_preds and all_targets:
            print(f"         --- Sample predictions (epoch {epoch}) ---")
            n_show = min(3, len(all_preds))
            for i in range(n_show):
                try:
                    print(f"         Target: {all_targets[i][:60]}")
                    print(f"         Pred:   {all_preds[i][:60]}")
                except UnicodeEncodeError:
                    print(f"         Target/Pred: [Arabic text - encoding hidden]")
                print(f"         CER:    {cer_scores[i]:.2%}")
                print()

        # Early stopping based on CER
        if marker:  # new best was saved
            patience_count = 0
        else:
            patience_count += 1
            if patience_count >= patience:
                print(f"\n  Early stopping at epoch {epoch} (no CER improvement for {patience} epochs)")
                break

    print("-" * 65)

    # ---- TEST SET EVALUATION ----
    if test_pairs:
        print(f"\n[test] Evaluating on {len(test_pairs)} held-out test samples...")
        test_ds = ArabicOCRDataset(test_pairs, augment=False)
        test_dl = DataLoader(test_ds, batch_size=batch_size, shuffle=False,
                             collate_fn=collate, num_workers=0, pin_memory=pin)

        # Load best model
        ckpt = torch.load(best_path, map_location=device)
        model.load_state_dict(ckpt['state_dict'])
        model.eval()

        test_preds = []
        test_targets_list = []

        with torch.no_grad():
            for imgs, targets, lengths, raw_labels in test_dl:
                imgs = imgs.to(device, non_blocking=True)
                if use_amp:
                    with autocast('cuda'):
                        out = model(imgs)
                else:
                    out = model(imgs)
                pred_indices = out.float().argmax(dim=2).cpu().numpy()
                for i, pred_seq in enumerate(pred_indices):
                    test_preds.append(decode_prediction(pred_seq.tolist(), char_list))
                    if i < len(raw_labels):
                        test_targets_list.append(raw_labels[i])

        test_cer = [compute_cer(p, t) for p, t in zip(test_preds, test_targets_list)]
        test_wer = [compute_wer(p, t) for p, t in zip(test_preds, test_targets_list)]
        avg_test_cer = float(np.mean(test_cer))
        avg_test_wer = float(np.mean(test_wer))

        print(f"[test] Test CER: {avg_test_cer:.2%}")
        print(f"[test] Test WER: {avg_test_wer:.2%}")
        print(f"[test] Exact matches: {sum(1 for c in test_cer if c == 0.0)}/{len(test_cer)}")
    else:
        avg_test_cer = -1.0
        avg_test_wer = -1.0

    # ---- SAVE TRAINING REPORT ----
    report = {
        'model': {
            'name': 'ArabicCRNN',
            'architecture': 'CNN(7 conv + BN + MaxPool) -> BiLSTM(2 layers, 256 hidden) -> CTC',
            'input_size': '(B, 1, 64, 256)',
            'num_classes': num_classes,
            'trainable_params': model.count_parameters(),
            'rnn_hidden': model.rnn_hidden,
            'rnn_layers': model.rnn_layers,
        },
        'training': {
            'total_epochs': epochs,
            'batch_size': batch_size,
            'learning_rate': lr,
            'optimizer': 'AdamW (weight_decay=1e-4)',
            'scheduler': 'CosineAnnealingWarmRestarts (T0=10)',
            'loss_function': 'CTCLoss(blank=0, zero_infinity=True)',
            'loss_description': 'Connectionist Temporal Classification; aligns variable-length '
                               'transcription with sequence of frame-wise predictions',
            'mixed_precision': use_amp,
            'device': device,
            'gpu_name': torch.cuda.get_device_name(0) if device == 'cuda' else 'N/A',
            'train_samples': len(train_pairs),
            'val_samples': len(val_pairs),
            'test_samples': len(test_pairs),
            'epoch_data_strategy': (
                {
                    'mode': 'sharded_cycling' if shard_mode == 'cycle' else 'sharded_cumulative',
                    'shard_mode': shard_mode,
                    'num_shards': epoch_shards,
                    'curriculum_by_label_length': curriculum,
                    'shard_sample_counts': [len(s) for s in train_shards] if train_shards else None,
                    'full_train_coverage_every_n_epochs': epoch_shards if use_shards and shard_mode == 'cycle' else 1,
                }
                if use_shards
                else {'mode': 'full_train_every_epoch'}
            ),
        },
        'results': {
            'best_epoch': best_epoch,
            'best_val_loss': round(best_val_loss, 6),
            'best_val_cer': round(best_val_cer, 4),
            'final_train_loss': history['train_loss'][-1] if history['train_loss'] else None,
            'final_val_loss': history['val_loss'][-1] if history['val_loss'] else None,
            'final_val_cer': history['val_cer'][-1] if history['val_cer'] else None,
            'final_val_wer': history['val_wer'][-1] if history['val_wer'] else None,
            'test_cer': round(avg_test_cer, 4) if avg_test_cer >= 0 else None,
            'test_wer': round(avg_test_wer, 4) if avg_test_wer >= 0 else None,
        },
        'history': history,
    }

    report_path = os.path.join(WEIGHTS_DIR, "training_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n[report] Training report saved -> {report_path}")

    # Print final summary
    print("\n" + "=" * 65)
    print("  TRAINING COMPLETE - FINAL RESULTS")
    print("=" * 65)
    print(f"  Best epoch:      {best_epoch}/{epochs}")
    print(f"  Best val loss:   {best_val_loss:.4f}")
    print(f"  Best val CER:    {best_val_cer:.2%}")
    if avg_test_cer >= 0:
        print(f"  Test CER:        {avg_test_cer:.2%}")
        print(f"  Test WER:        {avg_test_wer:.2%}")
    print(f"  Model params:    {model.count_parameters():,}")
    print(f"  Weights saved:   {best_path}")
    print("=" * 65)

    return best_path


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Train Arabic OCR CRNN on GPU")
    parser.add_argument('--epochs',      type=int,   default=30)
    parser.add_argument('--batch-size',  type=int,   default=64)
    parser.add_argument('--lr',          type=float, default=3e-4)
    parser.add_argument('--max-samples', type=int,   default=50000)
    parser.add_argument('--data',        type=str,   default=None,
                        help="Local dataset path")
    parser.add_argument('--val-ratio',   type=float, default=0.10)
    parser.add_argument('--test-ratio',  type=float, default=0.05)
    parser.add_argument(
        '--epoch-shards', type=int, default=8,
        help="Split training set into N disjoint shards (0 = full set every epoch). Default: 8.",
    )
    parser.add_argument(
        '--shard-mode', choices=['cumulative', 'cycle'], default='cumulative',
        help="cumulative: epoch k trains on shards 0..k-1, then full data (stable CTC). "
             "cycle: one shard per epoch only (fewer steps; may need many epochs).",
    )
    parser.add_argument(
        '--curriculum', action='store_true',
        help="With --epoch-shards >= 2, sort train pairs by label length before sharding "
             "(shorter strings in early shards).",
    )
    parser.add_argument('--shard-seed', type=int, default=42,
                        help="RNG seed for sharding shuffle (ignored if --curriculum).")
    parser.add_argument('--amp', action='store_true',
                        help="Enable CUDA float16 autocast (faster but CTC may become unstable).")
    args = parser.parse_args()

    # Device
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f"[main] Device: {device}")
    if device == 'cuda':
        print(f"[main] GPU: {torch.cuda.get_device_name(0)}")
        print(f"[main] VRAM: {torch.cuda.get_device_properties(0).total_memory / 1024**3:.1f} GB")
        # Enable TF32 for faster training on Ampere+ GPUs
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        torch.backends.cudnn.benchmark = True
    else:
        print("[main] WARNING: No GPU detected, training on CPU (will be slow)")

    # Dataset
    if args.data and os.path.isdir(args.data):
        ds_path = args.data
    else:
        print("[ERROR] Please provide --data path to the Arabic OCR dataset.")
        sys.exit(1)

    pairs = discover_pairs(ds_path)
    if not pairs:
        print("[ERROR] No image-label pairs found.")
        sys.exit(1)

    print(f"[dataset] Total pairs: {len(pairs)}")
    if len(pairs) > args.max_samples:
        rng = random.Random(42)
        rng.shuffle(pairs)
        pairs = pairs[:args.max_samples]
        print(f"[dataset] Capped to {args.max_samples} samples")

    # Split
    train_pairs, val_pairs, test_pairs = split_dataset(
        pairs, val_ratio=args.val_ratio, test_ratio=args.test_ratio
    )

    es = args.epoch_shards if args.epoch_shards >= 2 else 0

    # Train
    best_path = train_arabic_ocr(
        train_pairs, val_pairs, test_pairs,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        device=device,
        epoch_shards=es,
        curriculum=args.curriculum,
        shard_seed=args.shard_seed,
        use_amp=args.amp,
        shard_mode=args.shard_mode,
    )

    print(f"\n[done] Model saved -> {best_path}")


if __name__ == "__main__":
    main()
