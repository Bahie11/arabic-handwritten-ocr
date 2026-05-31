"""
stable_pipeline_v1.py
---------------------
Stable extraction pipeline that matches the logic which produced
the good `ecfekk_result.json` output.

Key design decisions (matches batch6_fullpage_extract.py):
  - Runs EasyOCR on the FULL PAGE (no zone cropping)
  - Scales small images up to ≥1500px before OCR
  - Keyword-based field detection (اسم المريض, تاريخ, رقم, etc.)
  - Minimal post-processing: Arabic-Indic digit normalisation only
  - No CRNN, no Tesseract, no complex confidence waterfalls
  - Outputs None for fields where nothing is found (not garbage)

Usage (standalone):
  python stable_pipeline_v1.py --image path/to/report.jpg

Usage (as module):
  from stable_pipeline_v1 import extract_fields_stable
  result = extract_fields_stable("path/to/report.jpg")
"""

from __future__ import annotations

import os
import re
import sys
import json
import argparse
import cv2                  # type: ignore
import numpy as np          # type: ignore
import torch                # type: ignore
from datetime import datetime
from typing import List, Tuple, Dict, Optional, Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

# ─── Arabic-Indic digit map (only normalization we do) ───────────────────────
_DIGIT_MAP = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')

def _norm(text: str) -> str:
    return text.translate(_DIGIT_MAP)


# ─── Label keyword lookup ─────────────────────────────────────────────────────
_NAME_LABELS   = ['اسم المريض', 'اسم الفرض', 'Patient Name', 'patient name', 'الاسم']
_DATE_LABELS   = ['تاريخ الكشف', 'التاريخ', 'تاريخ', 'Date', 'date']
_ID_LABELS     = ['رقم الكارت', 'رقم الوثيقة', 'رقم الكرت', 'رقم', 'Card No', 'ID']
_STAMP_LABELS  = ['ختم', 'stamp', 'Stamp', 'Seal']
_MED_LABELS    = ['MEDICATIONS', 'الأدوية', 'الدواء', 'MEDICATION', 'وصفة']
_DIAG_LABELS   = ['التشخيص', 'تشخيص', 'Diagnosis', 'diagnosis']

# Noise words to skip when building candidate name
_NAME_NOISE = {
    'claim', 'form', 'لايف', 'للخدمات', 'الطبية', 'life', 'healthcare',
    'اسم', 'المريض', 'مقدم', 'الخدمة', 'lfc', 'lfe', 'medical',
}

# Date patterns (after digit normalization)
_DATE_RE = re.compile(
    r'\b(\d{4}[/\-\.]\d{1,2}[/\-\.]\d{1,2})'   # YYYY/MM/DD
    r'|(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})'    # DD/MM/YYYY
    r'|(\d{2}[/\-\.]\d{1,2}[/\-\.]\d{2})\b'    # DD/MM/YY
)

# Life Healthcare card ID pattern: 7 digits starting with 04-09
_LIFE_ID_RE = re.compile(r'\b(0[4-9]\d{5})\b')
_ANY_ID_RE  = re.compile(r'\b(\d{7,12})\b')


# ─────────────────────────────────────────────────────────────────────────────
# 1. Load and upscale image
# ─────────────────────────────────────────────────────────────────────────────

def load_image(image_path: str) -> np.ndarray:
    """Load image as RGB numpy array, scale up if smaller than 1500px."""
    img = cv2.imread(image_path)
    if img is None:
        raise FileNotFoundError(f"Cannot open: {image_path}")
    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = img_rgb.shape[:2]
    if max(h, w) < 1500:
        scale = 1500 / max(h, w)
        img_rgb = cv2.resize(img_rgb, (int(w * scale), int(h * scale)),
                             interpolation=cv2.INTER_LANCZOS4)
    return img_rgb


# ─────────────────────────────────────────────────────────────────────────────
# 2. Full-page EasyOCR
# ─────────────────────────────────────────────────────────────────────────────

_easy_reader = None

def _get_reader():
    global _easy_reader
    if _easy_reader is None:
        print("[stable] Initialising EasyOCR (Arabic + English)...")
        _easy_reader = __import__('easyocr').Reader(
            ['ar', 'en'], gpu=torch.cuda.is_available()
        )
    return _easy_reader


def run_fullpage_ocr(img_rgb: np.ndarray) -> List[Tuple]:
    """
    Run EasyOCR on the full image.
    Returns list of (bbox, text, confidence) sorted top-to-bottom.
    """
    reader = _get_reader()
    results = reader.readtext(
        img_rgb, detail=1, paragraph=False,
        text_threshold=0.4, low_text=0.2
    )
    def _y_center(r):
        bbox = r[0]
        return (bbox[0][1] + bbox[2][1]) / 2
    results.sort(key=_y_center)
    return results


def _y_frac(result: Tuple, img_h: int) -> float:
    bbox = result[0]
    return ((bbox[0][1] + bbox[2][1]) / 2) / img_h


def _x_frac(result: Tuple, img_w: int) -> float:
    bbox = result[0]
    return ((bbox[0][0] + bbox[2][0]) / 2) / img_w


# ─────────────────────────────────────────────────────────────────────────────
# 3. Field extraction
# ─────────────────────────────────────────────────────────────────────────────

def _find_after_label(all_text: str, labels: List[str],
                      max_chars: int = 100) -> str:
    """Return text immediately after the first matching label."""
    for label in labels:
        idx = all_text.find(label)
        if idx != -1:
            fragment = all_text[idx + len(label): idx + len(label) + max_chars]
            return fragment.strip()
    return ''


def extract_patient_name(results: List[Tuple], img_h: int,
                         all_text: str) -> Optional[str]:
    """
    Extract patient name using two strategies:
    1. Text immediately after label keyword in full text
    2. Lines at 14–25% Y height that contain Arabic words (header zone)
    """
    # Strategy 1: after label
    fragment = _find_after_label(all_text, _NAME_LABELS, max_chars=80)
    if fragment:
        tokens = [t for t in fragment.split()
                  if len(t) > 1 and not t.isdigit()
                  and t.lower() not in _NAME_NOISE]
        candidate = ' '.join(tokens[:5])
        if len(candidate) > 2:
            return candidate

    # Strategy 2: header zone lines with Arabic text
    header = [r for r in results
              if 0.12 < _y_frac(r, img_h) < 0.26
              and any('\u0600' <= c <= '\u06FF' for c in r[1])]
    candidates = []
    for r in header:
        clean = ' '.join(
            t for t in r[1].split()
            if t.lower() not in _NAME_NOISE and len(t) > 1
        )
        if clean:
            candidates.append(clean)
    if candidates:
        return ' '.join(candidates[:2]).strip()

    return None


def extract_date(all_norm: str, all_text: str) -> Optional[str]:
    """Extract date from normalized full-page text."""
    # Try after date label
    fragment = _norm(_find_after_label(all_text, _DATE_LABELS, max_chars=40))
    for text in [fragment, all_norm]:
        m = _DATE_RE.search(text)
        if m:
            return next(g for g in m.groups() if g)
    return None


def extract_patient_id(all_norm: str) -> Optional[str]:
    """Extract patient/insurance ID. Prefers Life Healthcare format."""
    m = _LIFE_ID_RE.search(all_norm)
    if m:
        return m.group(1)
    m = _ANY_ID_RE.search(all_norm)
    if m:
        return m.group(1)
    return None


def extract_stamps(results: List[Tuple], img_h: int,
                   all_text: str) -> Optional[str]:
    """Extract stamp/seal text from bottom 22% of form."""
    stamp_lines = [r[1] for r in results if _y_frac(r, img_h) > 0.78]
    stamp = ' '.join(stamp_lines).strip()

    # Also look for doctor pattern
    dr = re.search(r'((?:الدكتور|Dr\.?)\s*[/\s]?\s*.{3,50})', all_text)
    if dr:
        stamp = dr.group(1).strip() + (' | ' + stamp if stamp else '')

    return stamp if stamp else None


def extract_medications(results: List[Tuple], img_h: int) -> List[str]:
    """Extract medication lines from middle/lower section of form."""
    meds = []
    in_meds = False
    for r in results:
        txt = r[1]
        yf = _y_frac(r, img_h)
        if any(lbl in txt.upper() or lbl in txt
               for lbl in _MED_LABELS):
            in_meds = True
            continue
        if in_meds and yf > 0.45:
            if yf > 0.82:
                break
            # Accept lines that look like medication items
            if (re.match(r'^\s*\d+\.', txt) or
                    re.search(r'\d+\s*mg|\d+\s*ml', txt, re.I) or
                    re.search(r'x\s*\d+|days?|tabs?', txt, re.I) or
                    any('\u0600' <= c <= '\u06FF' for c in txt)):
                meds.append(txt.strip())
    return meds


def extract_diagnosis(all_text: str) -> Optional[str]:
    """Extract diagnosis if a label is found."""
    fragment = _find_after_label(all_text, _DIAG_LABELS, max_chars=120)
    if fragment and len(fragment.strip()) > 2:
        return fragment.strip()
    return None


# ─────────────────────────────────────────────────────────────────────────────
# 4. Duplicate claim detection
# ─────────────────────────────────────────────────────────────────────────────

def check_duplicates(records: List[Dict[str, Any]]) -> None:
    """Flag records with same patient_id + same date as DUPLICATE_CLAIM."""
    seen: Dict[str, List[str]] = {}  # key: (patient_id, date) -> [filenames]
    for r in records:
        pid  = r.get('patient_id')
        date = r.get('date')
        if pid and date:
            key = f"{pid}|{date}"
            seen.setdefault(key, []).append(r['filename'])
    for r in records:
        pid  = r.get('patient_id')
        date = r.get('date')
        key  = f"{pid}|{date}" if pid and date else None
        if key and len(seen.get(key, [])) > 1:
            others = [f for f in seen[key] if f != r['filename']]
            r.setdefault('fraud_flags', []).append({
                'rule': 'DUPLICATE_CLAIM',
                'severity': 'CRITICAL',
                'detail': f"Same patient_id '{pid}' + date '{date}' also in: {others}"
            })


# ─────────────────────────────────────────────────────────────────────────────
# 5. Main extraction function
# ─────────────────────────────────────────────────────────────────────────────

def extract_fields_stable(image_path: str,
                           debug: bool = False) -> Dict[str, Any]:
    """
    Run the stable full-page EasyOCR extraction pipeline.

    Returns a structured dict. Fields not found are None (never garbage).
    If `debug=True`, includes raw OCR output in the result.
    """
    img_rgb = load_image(image_path)
    h, w = img_rgb.shape[:2]

    # 1. Full-page OCR
    results = run_fullpage_ocr(img_rgb)

    # 2. Flat text views
    all_text = ' '.join(r[1] for r in results)
    all_norm = _norm(all_text)

    # 3. Per-field extraction (minimal processing)
    patient_name = extract_patient_name(results, h, all_text)
    date         = extract_date(all_norm, all_text)
    patient_id   = extract_patient_id(all_norm)
    stamps       = extract_stamps(results, h, all_text)
    medications  = extract_medications(results, h)
    diagnosis    = extract_diagnosis(all_text)

    # 4. Overall OCR confidence
    confs = [r[2] for r in results if r[2] > 0]
    ocr_conf = round(float(np.mean(confs)), 3) if confs else 0.0

    # 5. Field-level confidence (average conf of tokens in that zone)
    def _zone_conf(y_lo: float, y_hi: float) -> float:
        zone = [r[2] for r in results
                if y_lo < _y_frac(r, h) < y_hi and r[2] > 0]
        return round(float(np.mean(zone)), 3) if zone else 0.0

    # Join medications list into semicolon-separated string (matches batch6 format)
    meds_str = '; '.join(medications) if medications else None

    result: Dict[str, Any] = {
        'filename':     os.path.basename(image_path),
        'patient_name': patient_name,
        'date':         date,
        'patient_id':   patient_id,
        'stamps':       stamps,
        'medications':  meds_str,
        'diagnosis':    diagnosis,
        'confidence': {
            'patient_name': _zone_conf(0.12, 0.26),
            'date':         _zone_conf(0.22, 0.30),
            'patient_id':   _zone_conf(0.13, 0.20),
            'stamps':       _zone_conf(0.78, 1.00),
            'overall':      ocr_conf,
        },
        'quality': (
            'complete' if sum(1 for v in [patient_name, date, patient_id, stamps]
                              if v) >= 4 else
            'partial'  if sum(1 for v in [patient_name, date, patient_id, stamps]
                              if v) >= 2 else
            'failed'
        ),
        'pipeline': 'stable_v1_easyocr',
        'processed_at': datetime.now().isoformat(timespec='seconds'),
    }

    if debug:
        result['_debug'] = {
            'raw_ocr_lines': [
                {'text': r[1], 'conf': round(r[2], 3),
                 'y_frac': round(_y_frac(r, h), 3)}
                for r in results
            ],
            'full_page_text': all_text[:2000],
        }

    return result


# ─────────────────────────────────────────────────────────────────────────────
# 6. CLI
# ─────────────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description='Stable Arabic OCR extraction pipeline (v1)'
    )
    ap.add_argument('--image', '-i', required=True,
                    help='Path to report image (JPG/PNG)')
    ap.add_argument('--out', '-o', default=None,
                    help='Output JSON path (default: print to stdout)')
    ap.add_argument('--debug', action='store_true',
                    help='Include raw OCR lines in output')
    args = ap.parse_args()

    if sys.platform == 'win32':
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:
            pass

    print(f'[stable_v1] Processing: {args.image}')
    result = extract_fields_stable(args.image, debug=args.debug)

    output = json.dumps(result, indent=2, ensure_ascii=False)
    print(output)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, 'w', encoding='utf-8') as f:
            f.write(output)
        print(f'[stable_v1] Saved → {args.out}')


if __name__ == '__main__':
    main()
