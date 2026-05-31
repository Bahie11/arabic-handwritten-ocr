"""
extractor.py
------------
End-to-end inference pipeline with Arabic crop zone support.

Loads a trained MedicalExtractionModel, runs images through CNN → RNN →
field detection → Arabic-calibrated crops → OCR → structured output.
"""

import os
import numpy as np  # type: ignore
import torch  # type: ignore
import cv2  # type: ignore
from typing import List, Dict, Tuple, Any, Optional

from src.preprocess  import preprocess_image, IMG_SIZE  # type: ignore
from src.rnn_model   import FIELD_LABELS  # type: ignore
from src.text_reader import TextReaderModel  # type: ignore
from src.output_writer import format_record, write_all  # type: ignore
from src.arabic_preprocess import (  # type: ignore
    crop_with_zones_separate,
    CLAIM_FORM_ZONES,
)

GRID_H = 16   # Height of CNN feature map (must match CombinedCNN.GRID)


# ─────────────────────────────────────────────────────────────────────────────
# Region cropping: feature-map rows → pixel coordinates
# ─────────────────────────────────────────────────────────────────────────────
def _rows_to_pixels(row_start: int, row_end: int,
                    img_h: int, img_w: int,
                    grid_h: int = GRID_H) -> Tuple[int, int, int, int]:
    scale = img_h / grid_h
    y1 = max(0, int(row_start * scale) - 5)
    y2 = min(img_h, int((row_end + 1) * scale) + 5)
    return 0, y1, img_w, y2


def crop_field_regions(rgb_np: np.ndarray,
                       detections: List[Dict[str, Any]]) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """
    Crops the original RGB image to each detected field region.
    Returns (raw_rgb_crops, enhanced_crops). RNN detections are informational only;
    zones come from CLAIM_FORM_ZONES.
    """
    return crop_with_zones_separate(rgb_np, zones=CLAIM_FORM_ZONES, enhance=True)



# ─────────────────────────────────────────────────────────────────────────────
# Per-image extraction
# ─────────────────────────────────────────────────────────────────────────────
def extract_report(model: Any,
                   image_path: str,
                   text_reader: TextReaderModel,
                   device: str = 'cpu',
                   conf_threshold: float = 0.4) -> Dict[str, Any]:
    """
    Full extraction pipeline for a single report image.

    Returns:
        Record dict ready for output_writer.format_record()
    """
    filename = os.path.basename(image_path)
    print(f"\n[extractor] Processing: {filename}")

    # 1. Preprocess
    tensor, rgb_np = preprocess_image(image_path, augment=False)
    tensor = tensor.unsqueeze(0).to(device)   # (1,3,1024,1024)

    # 2. CNN → feature map
    with torch.no_grad():
        features = model.cnn(tensor)          # (1,512,32,32)

    # 3. RNN → field detections
    detections = model.rnn.predict_fields(features,
                                           conf_threshold=conf_threshold)
    print(f"  RNN detected {len(detections)} field regions")

    # 4. Crop field regions from original image
    raw_crops, crops = crop_field_regions(rgb_np, detections)

    # 5. OCR each crop (CRNN + Vision use raw; EasyOCR uses enhanced)
    extracted = text_reader.read_fields(
        crops, raw_crops=raw_crops, full_page_rgb=rgb_np
    )

    # 6. Compute overall model confidence
    if detections:
        model_conf = float(np.mean([d['conf'] for d in detections]))
    else:
        model_conf = 0.0

    # 7. Format record
    record = format_record(filename, extracted, model_conf)
    return record


# ─────────────────────────────────────────────────────────────────────────────
# Batch extraction for entire Reports/ folder
# ─────────────────────────────────────────────────────────────────────────────
SUPPORTED_EXTS = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff'}


def extract_all(model: Any,
                reports_dir: str,
                device: str = 'cpu') -> List[Dict[str, Any]]:
    """
    Run extraction on every image in reports_dir.

    Args:
        model:       Trained MedicalExtractionModel (eval mode).
        reports_dir: Path to the Reports folder.
        device:      'cpu' or 'cuda'.

    Returns:
        List of record dicts (one per image).
    """
    text_reader = TextReaderModel()
    model.eval()

    image_files = sorted([
        os.path.join(reports_dir, f)
        for f in os.listdir(reports_dir)
        if os.path.splitext(f)[1].lower() in SUPPORTED_EXTS
    ])

    if not image_files:
        print(f"[extractor][WARN] No images found in: {reports_dir}")
        return []

    print(f"\n[extractor] Found {len(image_files)} images to process\n")
    records = []

    for img_path in image_files:
        try:
            record = extract_report(model, img_path, text_reader, device)
            records.append(record)
        except Exception as e:
            fname = os.path.basename(img_path)
            print(f"  [WARN] Failed on {fname}: {e}")
            records.append(format_record(fname, {}, 0.0))

    print(f"\n[extractor] Done — {len(records)} records extracted")
    return records
