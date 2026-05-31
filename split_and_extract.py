"""
split_and_extract.py
--------------------
1. Takes a collage image with 6 claim forms arranged in a 2-column x 3-row grid
2. Splits it into 6 individual form images
3. Saves them to Reports/Batch6/
4. Runs the full extraction pipeline (Google Vision + easyocr fallback)
5. Saves results to output/batch6_scan_results.csv

Usage:
  python split_and_extract.py --collage "path/to/collage.jpg"
  python split_and_extract.py --collage "path/to/collage.jpg" --credentials "credentials.json"
"""

import os
import sys
import argparse
import cv2  # type: ignore
import numpy as np  # type: ignore
from typing import List, Optional

# ── Paths ────────────────────────────────────────────────────────────────────
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
BATCH_DIR  = os.path.join(BASE_DIR, "Reports", "Batch6")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")


# ─────────────────────────────────────────────────────────────────────────────
# Step 1: Smart split — auto-detect grid OR manual crop
# ─────────────────────────────────────────────────────────────────────────────
def split_collage(collage_path: str,
                  rows: int = 3, cols: int = 2,
                  margin_pct: float = 0.01) -> List[np.ndarray]:
    """
    Split a collage image into individual form images.

    Args:
        collage_path: Path to the collage (3 rows × 2 columns grid).
        rows: Number of rows in the grid.
        cols: Number of columns in the grid.
        margin_pct: Fraction of cell size to remove as inner margin (reduces glare/border).

    Returns:
        List of 6 RGB numpy arrays (individual form images).
    """
    img = cv2.imread(collage_path)
    if img is None:
        raise FileNotFoundError(f"Cannot open image: {collage_path}")

    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = img_rgb.shape[:2]

    cell_h = h // rows
    cell_w = w // cols
    margin_h = int(cell_h * margin_pct)
    margin_w = int(cell_w * margin_pct)

    cells = []
    for r in range(rows):
        for c in range(cols):
            y1 = r * cell_h + margin_h
            y2 = (r + 1) * cell_h - margin_h
            x1 = c * cell_w + margin_w
            x2 = (c + 1) * cell_w - margin_w
            cell = img_rgb[y1:y2, x1:x2]
            cells.append(cell)

    return cells


def save_cells(cells: List[np.ndarray], output_dir: str) -> List[str]:
    """Save split cells to output_dir as JPEG files."""
    os.makedirs(output_dir, exist_ok=True)
    paths = []
    for i, cell in enumerate(cells):
        fname = f"form_{i+1:02d}.jpg"
        fpath = os.path.join(output_dir, fname)
        bgr   = cv2.cvtColor(cell, cv2.COLOR_RGB2BGR)
        cv2.imwrite(fpath, bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
        print(f"  [split] Saved form {i+1}/6 → {fpath}")
        paths.append(fpath)
    return paths


# ─────────────────────────────────────────────────────────────────────────────
# Step 2: Run extraction pipeline
# ─────────────────────────────────────────────────────────────────────────────
def run_extraction(reports_dir: str,
                   output_csv: str,
                   credentials: Optional[str] = None):
    """Run the full extract + evaluate pipeline on reports_dir."""
    sys.path.insert(0, BASE_DIR)

    # Set credentials before importing OCR
    if credentials:
        os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = os.path.abspath(credentials)
        print(f"[extract] Using Google Vision credentials: {credentials}")

    from src.preprocess     import preprocess_image  # type: ignore
    from src.arabic_preprocess import crop_with_zones_separate, CLAIM_FORM_ZONES  # type: ignore
    from src.text_reader    import TextReaderModel  # type: ignore
    from src.output_writer  import format_record, write_all  # type: ignore

    # Load model
    import torch  # type: ignore
    WEIGHTS = os.path.join(BASE_DIR, "weights", "best_model.pth")
    from src.train import MedicalExtractionModel  # type: ignore

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    model  = MedicalExtractionModel(pretrained_cnn=False).to(device)
    if os.path.exists(WEIGHTS):
        ckpt = torch.load(WEIGHTS, map_location=device, weights_only=True)
        model.load_state_dict(ckpt['model_state'])
        model.eval()
        print(f"[extract] Model loaded from {WEIGHTS}")
    else:
        print(f"[extract][WARN] No weights found at {WEIGHTS} — using untrained model")

    reader  = TextReaderModel()
    records = []

    SUPPORTED = {'.jpg', '.jpeg', '.png', '.bmp', '.tiff'}
    image_files = sorted([
        f for f in os.listdir(reports_dir)
        if os.path.splitext(f)[1].lower() in SUPPORTED
    ])

    print(f"\n[extract] Processing {len(image_files)} form images...\n")

    for fname in image_files:
        img_path = os.path.join(reports_dir, fname)
        try:
            _, rgb_np = preprocess_image(img_path, augment=False)
            raw_crops, crops = crop_with_zones_separate(rgb_np, zones=CLAIM_FORM_ZONES, enhance=True)
            print(f"\n→ {fname}")
            extracted = reader.read_fields(
                crops, raw_crops=raw_crops, full_page_rgb=rgb_np
            )
            record = format_record(fname, extracted, model_conf=0.0)
            records.append(record)
        except Exception as e:
            print(f"  [WARN] {fname}: {e}")
            records.append(format_record(fname, {}, 0.0))

    # Write outputs
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    paths = write_all(records)

    # Copy CSV to the custom named file
    import shutil
    shutil.copy(paths['csv'], output_csv)
    print(f"\n[done] Results saved → {output_csv}")
    print(f"[done] JSON          → {paths['json']}")

    # Run evaluation
    from src.evaluate import run_evaluation  # type: ignore
    run_evaluation()

    return records


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(
        description="Split 6-form collage image and extract claim data"
    )
    parser.add_argument(
        '--collage', type=str, required=True,
        help="Path to the collage image (2 cols x 3 rows = 6 forms)"
    )
    parser.add_argument(
        '--credentials', type=str, default=None,
        help="Path to Google Cloud Vision service account JSON key"
    )
    parser.add_argument(
        '--rows', type=int, default=3,
        help="Number of rows in the collage grid (default: 3)"
    )
    parser.add_argument(
        '--cols', type=int, default=2,
        help="Number of cols in the collage grid (default: 2)"
    )
    args = parser.parse_args()

    print("\n" + "=" * 60)
    print("  Medical Claim Form Batch Extractor")
    print(f"  Collage   : {args.collage}")
    print(f"  Grid      : {args.rows} rows x {args.cols} cols")
    print(f"  Output dir: {BATCH_DIR}")
    print("=" * 60 + "\n")

    # Step 1: Split
    print(f"[1/3] Splitting collage into {args.rows * args.cols} individual forms...")
    cells = split_collage(args.collage, rows=args.rows, cols=args.cols)
    save_cells(cells, BATCH_DIR)

    # Step 2: Extract
    output_csv = os.path.join(OUTPUT_DIR, "batch6_scan_results.csv")
    print(f"\n[2/3] Running extraction pipeline...")
    run_extraction(BATCH_DIR, output_csv, credentials=args.credentials)

    print(f"\n[3/3] Done!")
    print(f"\n  Open the results: {output_csv}")


if __name__ == "__main__":
    main()
