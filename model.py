"""
model.py
--------
Main entry point for the Medical Report Extraction System.

Usage:
  # Train the model on Reports/ folder (50 epochs)
  python model.py --mode train

  # Run inference / extract data from all reports
  python model.py --mode extract

  # Train then extract in one shot
  python model.py --mode all

  # Quick test (extract using heuristics only, no training needed)
  python model.py --mode test
"""

import argparse
import os
import sys
import torch  # type: ignore
from typing import Any, List, Dict, Optional, Set

# ── Make sure src/ is on the path ────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

REPORTS_DIR = os.path.join(BASE_DIR, "Reports")
OUTPUT_DIR  = os.path.join(BASE_DIR, "output")
WEIGHTS_DIR = os.path.join(BASE_DIR, "weights")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def get_device() -> str:
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f"[model.py] Using device: {device}")
    return device


def banner():
    print("""
+--------------------------------------------------------------+
|      Medical Report Extraction System  --  CNN + RNN         |
|  Fields: Patient Name | Date | ID | Stamps                   |
+--------------------------------------------------------------+
""")


# ─────────────────────────────────────────────────────────────────────────────
# Mode: train
# ─────────────────────────────────────────────────────────────────────────────
def run_train(args):
    from src.train import train  # type: ignore
    model = train(
        reports_dir=REPORTS_DIR,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        val_split=0.2,
        patience=args.patience,
        pretrained=not args.no_pretrain,
        device=get_device(),
    )
    return model


# ─────────────────────────────────────────────────────────────────────────────
# Mode: extract
# ─────────────────────────────────────────────────────────────────────────────
def run_extract(model: Any = None) -> List[Dict[str, Any]]:
    from src.train      import load_model  # type: ignore
    from src.extractor  import extract_all  # type: ignore
    from src.output_writer import write_all  # type: ignore

    device = get_device()
    if model is None:
        model = load_model(device=device)

    records = extract_all(model, REPORTS_DIR, device=device)

    if records:
        paths = write_all(records)
        print("\n" + "─" * 60)
        print("  Output files written:")
        for fmt, path in paths.items():
            print(f"    {fmt.upper():5s} -> {path}")
        print("-" * 60)
    else:
        print("[model.py] No records extracted.")

    return records


# ─────────────────────────────────────────────────────────────────────────────
# Mode: test  (heuristic-only, no model weights needed)
# ─────────────────────────────────────────────────────────────────────────────
def run_test():
    """
    Quick test: run OCR on heuristic crops only (no CNN/RNN training needed).
    Useful for validating OCR + output pipeline immediately.
    """
    import cv2  # type: ignore
    from src.preprocess    import preprocess_image, IMG_SIZE  # type: ignore
    from src.text_reader   import TextReaderModel  # type: ignore
    from src.output_writer import format_record, write_all  # type: ignore

    SUPPORTED: Set[str] = {'.png', '.jpg', '.jpeg', '.bmp'}
    image_files: List[str] = sorted([
        os.path.join(REPORTS_DIR, f)
        for f in os.listdir(REPORTS_DIR)
        if os.path.splitext(f)[1].lower() in SUPPORTED
    ])

    if not image_files:
        print("[test] No images found in Reports/")
        return

    print(f"[test] Quick OCR test on {len(image_files)} images "
          "(heuristic crops, no CNN+RNN needed)\n")

    reader: Any = TextReaderModel()
    records: List[Dict[str, Any]] = []

    for img_path in image_files:
        fname = os.path.basename(img_path)
        try:
            _, rgb_np = preprocess_image(img_path, augment=False)
            h, w = rgb_np.shape[:2]

            # Heuristic zone crops
            crops: Dict[str, Any] = {
                'name':  rgb_np[int(0.00*h):int(0.12*h), 0:w],
                'date':  rgb_np[int(0.10*h):int(0.22*h), 0:w],
                'id':    rgb_np[int(0.18*h):int(0.30*h), 0:w],
                'stamp': rgb_np[int(0.75*h):int(1.00*h), 0:w],
            }

            print(f"\n→ {fname}")
            extracted = reader.read_fields(crops, raw_crops=crops, full_page_rgb=rgb_np)
            record = format_record(fname, extracted, model_conf=0.0)
            records.append(record)
        except Exception as e:
            print(f"  [WARN] {fname}: {e}")
            records.append(format_record(fname, {}, 0.0))

    paths = write_all(records)
    print("\n" + "-" * 60)
    print("  Output files written:")
    for fmt, path in paths.items():
        print(f"    {fmt.upper():5s} -> {path}")
    print("-" * 60)

    # Auto-evaluate after test run
    from src.evaluate import run_evaluation  # type: ignore
    run_evaluation()


# ─────────────────────────────────────────────────────────────────────────────
# Mode: fraud
# ─────────────────────────────────────────────────────────────────────────────
def run_fraud(args: Any):
    """
    Fraud detection pipeline:
      1. Danaya AI  — image tamper / deepfake detection
      2. FWA engine — claim-level fraud rules (duplicate, inflated Rx, etc.)
    Reads the most recent extracted_data.json (or --input path).
    Writes output/fraud_report.json + output/fraud_report.csv
    """
    from src.fraud_report import run_fraud_pipeline  # type: ignore

    input_json = getattr(args, 'fraud_input', None) or \
                 os.path.join(OUTPUT_DIR, 'extracted_data.json')

    if not os.path.isfile(input_json):
        print(f"[fraud] ERROR: Input JSON not found: {input_json}")
        print("[fraud] Run --mode extract first to generate extracted_data.json")
        return

    danaya_key = getattr(args, 'danaya_key', None) or \
                 os.environ.get('DANAYA_API_KEY')

    run_fraud_pipeline(
        input_json  = input_json,
        images_dir  = REPORTS_DIR,
        danaya_key  = danaya_key,
    )


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def parse_args():
    parser = argparse.ArgumentParser(
        description="Medical Report Extraction System — CNN + RNN"
    )
    parser.add_argument('--mode',
                        choices=['train', 'extract', 'all', 'test', 'evaluate', 'fraud'],
                        default='all',
                        help="train=train only | extract=infer only | "
                             "all=train+extract+evaluate | "
                             "test=heuristic OCR + evaluate | "
                             "evaluate=score existing output | "
                             "fraud=Danaya + FWA fraud detection")
    parser.add_argument('--epochs',     type=int,   default=50)
    parser.add_argument('--batch-size', type=int,   default=4)
    parser.add_argument('--lr',         type=float, default=3e-4)
    parser.add_argument('--patience',   type=int,   default=10,
                        help="Early stopping patience")
    parser.add_argument('--reports-dir', type=str, default=None,
                        help="Path to reports folder (default: Reports/)")
    parser.add_argument('--credentials', type=str, default=None,
                        help="Path to Google Cloud service account JSON key "
                             "(enables Google Vision API OCR)")
    parser.add_argument('--no-pretrain', action='store_true',
                        help="Disable pretrained ResNet-18 weights")
    parser.add_argument('--danaya-key', dest='danaya_key', type=str, default=None,
                        help="Danaya AI API key for image tamper detection")
    parser.add_argument('--fraud-input', dest='fraud_input', type=str, default=None,
                        help="Path to claims JSON for fraud mode (default: output/extracted_data.json)")
    return parser.parse_args()


def main():
    banner()
    args = parse_args()

    # Allow overriding the reports directory from CLI
    global REPORTS_DIR
    if args.reports_dir:
        REPORTS_DIR = os.path.abspath(args.reports_dir)

    # Google Vision credentials — set before any OCR import
    if args.credentials:
        creds_path = os.path.abspath(args.credentials)
        os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = creds_path
        print(f"[model.py] Google Vision credentials: {creds_path}")
        from src.vision_ocr import set_vision_credentials  # type: ignore
        set_vision_credentials(creds_path)

    os.makedirs(OUTPUT_DIR,  exist_ok=True)
    os.makedirs(WEIGHTS_DIR, exist_ok=True)

    if not os.path.isdir(REPORTS_DIR):
        print(f"[ERROR] Reports directory not found: {REPORTS_DIR}")
        sys.exit(1)

    if args.mode == 'train':
        run_train(args)

    elif args.mode == 'extract':
        run_extract()

    elif args.mode == 'all':
        model = run_train(args)
        run_extract(model=model)
        from src.evaluate import run_evaluation  # type: ignore
        run_evaluation()

    elif args.mode == 'test':
        run_test()   # evaluate is now called inside run_test()

    elif args.mode == 'evaluate':
        from src.evaluate import run_evaluation  # type: ignore
        run_evaluation()

    elif args.mode == 'fraud':
        run_fraud(args)


if __name__ == '__main__':
    main()
