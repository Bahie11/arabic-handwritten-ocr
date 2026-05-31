"""
dataset.py
----------
PyTorch Dataset for medical claim form images.

Since we have no human-labeled bounding boxes, we use a heuristic
template to generate pseudo-labels based on known claim form structure:
  - Top 20% of image   → patient name + ID + date (header region)
  - Bottom 20%         → stamps / clinic seal
  - Middle 60%         → medical content (other)

The dataset feeds the CNN+RNN training loop.
"""

import os
import random
import torch  # type: ignore
from torch.utils.data import Dataset, DataLoader  # type: ignore
from PIL import Image  # type: ignore
from typing import Tuple, List, Dict, Any, Optional  # type: ignore
import numpy as np  # type: ignore

from src.preprocess import preprocess_image, IMG_SIZE  # type: ignore

# Field label mapping  (must match rnn_model.FIELD_LABELS)
FIELD_LABELS = {'name': 0, 'date': 1, 'id': 2, 'stamp': 3, 'other': 4}
NUM_CLASSES  = len(FIELD_LABELS)

# Heuristic zone definitions tuned to Life Healthcare claim form layout
# (aligned with CLAIM_FORM_ZONES in arabic_preprocess.py)
ZONE_MAP = {
    # اسم المريض — patient name: right side of header strip
    (0.155, 0.230): 'name',
    # تاريخ الكشف — date: left side, second header row
    (0.220, 0.285): 'date',
    # رقم الكارت — insurance ID: center, first claim-number row
    (0.130, 0.185): 'id',
    # Stamp / hospital seal — bottom of form
    (0.720, 0.950): 'stamp',
}


def _zone_label(row_idx: int, total_rows: int) -> int:
    """
    Returns the FIELD_LABELS index for a given row in the feature grid.
    Uses the heuristic zone map.
    """
    frac = row_idx / total_rows
    for (start, end), label in ZONE_MAP.items():
        if start <= frac < end:
            return FIELD_LABELS[label]
    return FIELD_LABELS['other']


def make_pseudo_labels(grid_h: int = 16) -> Tuple[torch.Tensor, torch.Tensor]:
    """
    Generates pseudo-labels for a feature map of height grid_h.

    Returns:
        class_labels: LongTensor  (grid_h,)   — field class per row
        bbox_labels:  FloatTensor (grid_h, 2) — (y_center_norm, height_norm)
    """
    class_labels = torch.zeros(grid_h, dtype=torch.long)
    bbox_labels  = torch.zeros(grid_h, 2, dtype=torch.float)

    for r in range(grid_h):
        cls = _zone_label(r, grid_h)
        class_labels[r] = cls
        # Bounding box: y_center and height in [0,1] normalised coords
        y_center = r / grid_h
        height   = 1.0 / grid_h
        bbox_labels[r] = torch.tensor([y_center, height])

    return class_labels, bbox_labels


# ─────────────────────────────────────────────────────────────────────────────
# Dataset Class
# ─────────────────────────────────────────────────────────────────────────────
class MedicalReportDataset(Dataset):
    """
    Loads all images from `reports_dir` and provides:
      image_tensor: (3, 1024, 1024) preprocessed + augmented
      class_labels: (16,) LongTensor of pseudo field labels per row
      bbox_labels:  (16, 2) FloatTensor of bbox coords per row
      path:         str filename
    """

    SUPPORTED = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff'}

    def __init__(self, reports_dir: str, augment: bool = False,
                 grid_h: int = 16):
        self.reports_dir = reports_dir
        self.augment     = augment
        self.grid_h      = grid_h
        self.samples     = self._discover_files()

        if len(self.samples) == 0:
            raise RuntimeError(f"No supported images found in: {reports_dir}")
        print(f"[dataset] {len(self.samples)} images found "
              f"({'train+aug' if augment else 'val'} mode)")

    def _discover_files(self) -> List[str]:
        files = []
        for fname in sorted(os.listdir(self.reports_dir)):
            if os.path.splitext(fname)[1].lower() in self.SUPPORTED:
                files.append(os.path.join(self.reports_dir, fname))
        return files

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx: int) -> Dict[str, Any]:
        path = self.samples[idx]
        tensor, _ = preprocess_image(path, augment=self.augment)
        cls_labels, bbox_labels = make_pseudo_labels(self.grid_h)

        return {
            'image':       tensor,       # (3, 1024, 1024)
            'cls_labels':  cls_labels,   # (32,)
            'bbox_labels': bbox_labels,  # (32, 2)
            'path':        path,
        }


# ─────────────────────────────────────────────────────────────────────────────
# DataLoader Factory
# ─────────────────────────────────────────────────────────────────────────────
def make_dataloaders(reports_dir: str,
                     val_split:   float = 0.2,
                     batch_size:  int   = 4,
                     num_workers: int   = 0,
                     seed:        int   = 42) -> Tuple[DataLoader, DataLoader]:
    """
    Splits the reports folder into train/val and returns DataLoaders.
    """
    all_files = [
        os.path.join(reports_dir, f)
        for f in sorted(os.listdir(reports_dir))
        if os.path.splitext(f)[1].lower() in MedicalReportDataset.SUPPORTED
    ]

    random.seed(seed)
    random.shuffle(all_files)
    n_val   = max(1, int(len(all_files) * val_split))
    val_f   = all_files[:n_val]  # type: ignore
    train_f = all_files[n_val:]  # type: ignore

    # Build split datasets (override samples directly)
    train_ds         = MedicalReportDataset(reports_dir, augment=True)
    train_ds.samples = train_f

    val_ds           = MedicalReportDataset(reports_dir, augment=False)
    val_ds.samples   = val_f

    print(f"[dataset] Split: {len(train_f)} train | {len(val_f)} val")

    train_loader = DataLoader(train_ds, batch_size=batch_size, shuffle=True,
                              num_workers=num_workers, pin_memory=True,
                              drop_last=(len(train_f) > batch_size))
    val_loader   = DataLoader(val_ds,   batch_size=1,          shuffle=False,
                              num_workers=num_workers)

    return train_loader, val_loader
