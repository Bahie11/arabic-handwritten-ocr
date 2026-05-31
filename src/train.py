"""
train.py
--------
Training loop for the CNN+RNN medical report field extraction model.

Architecture trained end-to-end:
  CombinedCNN (3 CNNs) → FieldRNN (BiLSTM + GRU) → cls_head + bbox_head

Losses:
  - CrossEntropyLoss: field classification per row
  - SmoothL1Loss:     bounding box regression per row

Optimiser:  AdamW with OneCycleLR scheduler
Epochs:     50 (with early stopping, patience=10)
Saves best model weights to: weights/best_model.pth
"""

import os
import time
import torch  # type: ignore
import torch.nn as nn  # type: ignore
from torch.optim import AdamW  # type: ignore
from torch.optim.lr_scheduler import OneCycleLR  # type: ignore
from tqdm import tqdm  # type: ignore
from typing import Any, Optional, cast, Dict, List

from src.cnn_backbone import CombinedCNN  # type: ignore
from src.rnn_model    import FieldRNN, NUM_CLASSES  # type: ignore
from src.dataset      import make_dataloaders  # type: ignore

WEIGHTS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "weights")


# ─────────────────────────────────────────────────────────────────────────────
# Full Model: CNN backbone + RNN head
# ─────────────────────────────────────────────────────────────────────────────
class MedicalExtractionModel(nn.Module):
    """
    End-to-end model:
      Input:  (B, 3, 1024, 1024)
      Output: logits (B, 32, 5),  bbox (B, 32, 2)
    """
    def __init__(self, pretrained_cnn: bool = True):
        super().__init__()
        self.cnn = CombinedCNN(pretrained=pretrained_cnn)
        self.rnn = FieldRNN(
            cnn_channels=512,
            lstm_hidden=256,
            gru_hidden=256,
            lstm_layers=3,
            gru_layers=3,
            dropout=0.3,
        )

    def forward(self, x: torch.Tensor):
        features = self.cnn(x)               # (B, 512, 32, 32)
        logits, bbox = self.rnn(features)    # (B, 32, 5), (B, 32, 2)
        return logits, bbox


# ─────────────────────────────────────────────────────────────────────────────
# Training Loop
# ─────────────────────────────────────────────────────────────────────────────
def train(reports_dir:   str,
          epochs:        int   = 50,
          batch_size:    int   = 4,
          lr:            float = 3e-4,
          val_split:     float = 0.2,
          patience:      int   = 10,
          pretrained:    bool  = True,
          device:        Optional[str] = None) -> MedicalExtractionModel:
    """
    Full training function.

    Args:
        reports_dir:  Path to the Reports/ folder.
        epochs:       Number of training epochs.
        batch_size:   Batch size per step.
        lr:           Peak learning rate for OneCycleLR.
        val_split:    Fraction of data held out for validation.
        patience:     Early stopping patience (epochs without val improvement).
        pretrained:   Whether to initialise DeepCNN with pretrained ResNet-18.
        device:       'cuda' | 'cpu'. Auto-detects if None.

    Returns:
        Trained MedicalExtractionModel (best checkpoint loaded).
    """
    if device is None:
        device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f"\n{'='*60}")
    print(f"  Medical Report Extraction — Training")
    print(f"  Device : {device}")
    print(f"  Epochs : {epochs}  |  Batch : {batch_size}  |  LR : {lr}")
    print(f"{'='*60}\n")

    # ── Data ────────────────────────────────────────────────────────────────
    train_loader, val_loader = make_dataloaders(
        reports_dir, val_split=val_split,
        batch_size=batch_size, num_workers=0,
    )

    # ── Model ───────────────────────────────────────────────────────────────
    model = MedicalExtractionModel(pretrained_cnn=pretrained).to(device)

    # ── Loss functions ───────────────────────────────────────────────────────
    ce_loss    = nn.CrossEntropyLoss()
    bbox_loss  = nn.SmoothL1Loss()

    # ── Optimiser + LR Scheduler ─────────────────────────────────────────────
    optimizer = AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    scheduler = OneCycleLR(
        optimizer,
        max_lr=lr,
        steps_per_epoch=max(len(train_loader), 1),
        epochs=epochs,
        pct_start=0.1,
        anneal_strategy='cos',
    )

    # ── Training state ───────────────────────────────────────────────────────
    best_val_loss  = float('inf')
    patience_count = 0
    os.makedirs(WEIGHTS_DIR, exist_ok=True)
    best_ckpt = os.path.join(WEIGHTS_DIR, "best_model.pth")

    history = {'train_loss': [], 'val_loss': [], 'train_acc': [], 'val_acc': []}

    for epoch in range(1, epochs + 1):
        t0 = time.time()

        # ── Train ────────────────────────────────────────────────────────────
        model.train()
        train_loss = 0.0
        train_correct = 0
        train_total   = 0

        pbar = tqdm(train_loader,
                    desc=f"Epoch {epoch:03d}/{epochs} [TRAIN]",
                    leave=False)
        for batch in pbar:
            imgs: torch.Tensor       = cast(torch.Tensor, batch['image']).to(device)
            cls_labels: torch.Tensor = cast(torch.Tensor, batch['cls_labels']).to(device)
            bbox_tgt: torch.Tensor   = cast(torch.Tensor, batch['bbox_labels']).to(device)

            optimizer.zero_grad()

            logits: torch.Tensor
            bbox_pred: torch.Tensor
            logits, bbox_pred = model(imgs)   # (B,32,5), (B,32,2)

            # Classification loss
            B, H, C = logits.shape
            loss_cls  = ce_loss(logits.view(B*H, C), cls_labels.view(B*H))  # type: ignore

            # Bounding box regression loss (only on non-"other" rows)
            mask: torch.Tensor = cast(torch.Tensor, cls_labels != 4).view(B*H)   # 4 = 'other' # type: ignore
            if mask.sum() > 0:
                loss_bbox = bbox_loss(
                    bbox_pred.view(B*H, 2)[mask],  # type: ignore
                    bbox_tgt.view(B*H, 2)[mask],   # type: ignore
                )
            else:
                loss_bbox = torch.tensor(0.0, device=device)

            loss = loss_cls + 0.5 * loss_bbox
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)  # type: ignore
            optimizer.step()
            scheduler.step()  # type: ignore

            train_loss += float(loss.item()) * int(B)  # type: ignore
            preds = logits.argmax(dim=-1)           # (B,32)
            train_correct += int((preds == cls_labels).sum().item())  # type: ignore
            train_total   += int(B) * int(H)  # type: ignore
            pbar.set_postfix(loss=f"{loss.item():.4f}")

        avg_train_loss = train_loss / max(len(cast(List, train_loader.dataset)), 1)
        avg_train_acc  = train_correct / max(train_total, 1)

        # ── Validation ───────────────────────────────────────────────────────
        model.eval()  # type: ignore
        val_loss: float   = 0.0
        val_correct: int = 0
        val_total: int   = 0

        with torch.no_grad():
            for batch in val_loader:
                imgs: torch.Tensor       = cast(torch.Tensor, batch['image']).to(device)
                cls_labels: torch.Tensor = cast(torch.Tensor, batch['cls_labels']).to(device)
                bbox_tgt: torch.Tensor   = cast(torch.Tensor, batch['bbox_labels']).to(device)

                logits: torch.Tensor
                bbox_pred: torch.Tensor
                logits, bbox_pred = model(imgs)
                B, H, C = logits.shape

                lc = ce_loss(logits.view(B*H, C), cls_labels.view(B*H))  # type: ignore
                mask: torch.Tensor = cast(torch.Tensor, cls_labels != 4).view(B*H)  # type: ignore
                if int(mask.sum()) > 0:  # type: ignore
                    lb = bbox_loss(bbox_pred.view(B*H,2)[mask],  # type: ignore
                                   bbox_tgt.view(B*H,2)[mask])   # type: ignore
                else:
                    lb = torch.tensor(0.0)

                val_loss += (lc + 0.5*lb).item() * B
                val_correct += (logits.argmax(-1) == cls_labels).sum().item()  # type: ignore
                val_total   += B * H

        avg_val_loss = val_loss / max(len(cast(List, val_loader.dataset)), 1)
        avg_val_acc  = val_correct / max(val_total, 1)

        history['train_loss'].append(avg_train_loss)  # type: ignore
        history['val_loss'].append(avg_val_loss)  # type: ignore
        history['train_acc'].append(avg_train_acc)  # type: ignore
        history['val_acc'].append(avg_val_acc)  # type: ignore

        elapsed = time.time() - t0
        print(f"Epoch {epoch:03d}/{epochs}  "
              f"train_loss={avg_train_loss:.4f}  train_acc={avg_train_acc:.2%}  "
              f"| val_loss={avg_val_loss:.4f}  val_acc={avg_val_acc:.2%}  "
              f"[{elapsed:.1f}s]")

        # ── Early stopping + checkpoint ──────────────────────────────────────
        if avg_val_loss < best_val_loss:
            best_val_loss  = avg_val_loss
            patience_count = 0
            torch.save({
                'epoch':       epoch,
                'model_state': model.state_dict(),
                'optim_state': optimizer.state_dict(),
                'val_loss':    best_val_loss,
                'val_acc':     avg_val_acc,
                'history':     history,
            }, best_ckpt)
            print(f"  ✓ Best model saved (val_loss={best_val_loss:.4f})")
        else:
            patience_count += 1  # type: ignore
            if patience_count >= patience:
                print(f"\n  ⟳ Early stopping at epoch {epoch} "
                      f"(no improvement for {patience} epochs)")
                break

    # ── Load best weights ────────────────────────────────────────────────────
    if os.path.exists(best_ckpt):
        ckpt = torch.load(best_ckpt, map_location=device, weights_only=True)
        model.load_state_dict(ckpt['model_state'])
        print(f"\n  Best checkpoint: epoch {ckpt['epoch']}, "
              f"val_loss={ckpt['val_loss']:.4f}, "
              f"val_acc={ckpt['val_acc']:.2%}")

    print("\n  Training complete.\n")
    return model


def load_model(device: Optional[str] = None) -> MedicalExtractionModel:
    """
    Load saved model from weights/best_model.pth.
    """
    if device is None:
        device = 'cuda' if torch.cuda.is_available() else 'cpu'
    best_ckpt = os.path.join(WEIGHTS_DIR, "best_model.pth")
    model = MedicalExtractionModel(pretrained_cnn=False).to(device)
    if os.path.exists(best_ckpt):
        ckpt = torch.load(best_ckpt, map_location=device, weights_only=True)
        model.load_state_dict(ckpt['model_state'])
        print(f"[train] Model loaded from {best_ckpt}")
    else:
        print("[train][WARN] No saved weights found — using untrained model")
    model.eval()
    return model
