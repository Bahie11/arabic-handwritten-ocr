import os
import sys
import json
from datetime import datetime

# Add project root to path
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from src.text_reader import TextReaderModel
from src.arabic_preprocess import crop_with_zones_separate, CLAIM_FORM_ZONES
from src.preprocess import preprocess_image
from src.output_writer import format_record

def run_single_extraction(image_path, output_json, credentials_path=None):
    if credentials_path:
        from src.vision_ocr import set_vision_credentials  # type: ignore
        set_vision_credentials(credentials_path)
        print(f"[wdcrr] Google Vision key: {os.path.abspath(credentials_path)}")

    print(f"[wdcrr] Processing: {image_path}")

    if not os.path.exists(image_path):
        print(f"[ERROR] Image not found: {image_path}")
        return

    # 1. Preprocess
    _, rgb_np = preprocess_image(image_path, augment=False)
    
    # 2. Crop (raw for CRNN/Vision, enhanced for EasyOCR)
    raw_crops, crops = crop_with_zones_separate(rgb_np, zones=CLAIM_FORM_ZONES, enhance=True)

    # 3. Read
    reader = TextReaderModel()
    extracted = reader.read_fields(crops, raw_crops=raw_crops, full_page_rgb=rgb_np)
    
    # 4. Format
    record = format_record(os.path.basename(image_path), extracted, model_conf=0.95)
    
    # 5. Save
    os.makedirs(os.path.dirname(output_json), exist_ok=True)
    with open(output_json, 'w', encoding='utf-8') as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
    
    print(f"[wdcrr] Done! Results saved to: {output_json}")
    print(json.dumps(record, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    # Ensure UTF-8 output on Windows
    if sys.platform == "win32":
        try:
            import codecs
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass

    import argparse
    import torch

    ap = argparse.ArgumentParser(description="Extract fields from one claim form image")
    ap.add_argument("--image", "-i", default=None, help="Path to JPEG/PNG report")
    ap.add_argument("--out", "-o", default=None, help="Output JSON path")
    ap.add_argument(
        "--credentials", "-c", default=None,
        help="Path to GCP service account JSON (enables Google Vision OCR)",
    )
    args = ap.parse_args()

    print(f"[wdcrr] CUDA available: {torch.cuda.is_available()}")
    if torch.cuda.is_available():
        print(f"[wdcrr] Device: {torch.cuda.get_device_name(0)}")
    else:
        print("[wdcrr] GPU not detected by Torch. Consider installing CUDA-enabled Torch.")

    img = args.image or os.path.join(BASE_DIR, "Reports", "Real", "wdcrr.jpeg")
    out = args.out or os.path.join(BASE_DIR, "output", "wdcrr_result.json")
    run_single_extraction(img, out, credentials_path=args.credentials)
