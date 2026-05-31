"""
batch6_fullpage_extract.py
--------------------------
Runs easyocr on the FULL PAGE of each form in Reports/Batch6/form_0*.jpg
then uses keyword/pattern matching to extract:
  - patient_name  (اسم المريض label)
  - date          (تاريخ الكشف label)
  - patient_id    (رقم الوثيقة / رقم الكارت)
  - stamps        (bottom seal text)
  - medications   (bonus: medication list)

Saves results to output/batch6_scan_results.csv
"""

import os
import re
import csv
import sys
import cv2  # type: ignore
import torch  # type: ignore
from typing import List, Tuple, Dict
import numpy as np  # type: ignore
from datetime import datetime

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
BATCH_DIR  = os.path.join(BASE_DIR, "Reports", "Batch6")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
OUTPUT_CSV = os.path.join(OUTPUT_DIR, "batch6_scan_results.csv")

sys.path.insert(0, BASE_DIR)

# ── Import easyocr (Arabic + English) ────────────────────────────────────────
import easyocr  # type: ignore
_READER = None

def get_reader():
    global _READER
    if _READER is None:
        print("[ocr] Initialising easyocr (Arabic + English)...")
        _READER = easyocr.Reader(['ar', 'en'], gpu=torch.cuda.is_available())
    return _READER


# ─────────────────────────────────────────────────────────────────────────────
# Full-page OCR
# ─────────────────────────────────────────────────────────────────────────────
def ocr_full_page(image_path: str) -> List[Tuple]:
    """
    Run easyocr on the entire form image.
    Returns list of (bbox, text, confidence) sorted top-to-bottom.
    """
    img = cv2.imread(image_path)
    if img is None:
        raise FileNotFoundError(image_path)
    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    # Scale up slightly if image is small
    h, w = img_rgb.shape[:2]
    if max(h, w) < 1500:
        scale  = 1500 / max(h, w)
        img_rgb = cv2.resize(img_rgb, (int(w*scale), int(h*scale)),
                             interpolation=cv2.INTER_LANCZOS4)

    reader  = get_reader()
    results = reader.readtext(img_rgb, detail=1, paragraph=False,
                              text_threshold=0.4, low_text=0.2)

    # Sort top-to-bottom by y-center of bounding box
    def y_center(r):
        bbox = r[0]
        return (bbox[0][1] + bbox[2][1]) / 2

    results.sort(key=y_center)
    return results


# ─────────────────────────────────────────────────────────────────────────────
# Field extraction helpers
# ─────────────────────────────────────────────────────────────────────────────
_NORM_MAP = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')

def _norm(text: str) -> str:
    return text.translate(_NORM_MAP)


def _y_frac(result, img_h: int) -> float:
    bbox = result[0]
    return ((bbox[0][1] + bbox[2][1]) / 2) / img_h


def extract_fields(results: List, img_h: int) -> Dict:
    """
    Parse easyocr results into field values using:
    - Zone fractions (form header is ~top 25%)
    - Keywords adjacent to field labels (اسم المريض, تاريخ, رقم)
    - Pattern matching (dates, 7-digit IDs)
    """
    # Collect all text with position
    lines = [(r[1], r[2], _y_frac(r, img_h)) for r in results]
    all_text = " ".join(l[0] for l in lines)
    all_norm = _norm(all_text)

    # ── Patient Name ──────────────────────────────────────────────────────────
    # اسم المريض is printed on the form; the handwritten name follows inline
    name = ""
    name_kws = ['اسم المريض', 'اسم الفرض', 'Patient', 'patient']
    for kw in name_kws:
        idx = all_text.find(kw)
        if idx != -1:
            # Take the text that appears right after the keyword
            fragment = all_text[idx + len(kw):idx + len(kw) + 80].strip()  # type: ignore
            # Remove noise tokens (digits, short symbols)
            tokens = [t for t in fragment.split() if len(t) > 1 and not t.isdigit()]  # type: ignore
            tokens = tokens[:5]  # type: ignore
            candidate = " ".join(tokens)
            if len(candidate) > 2:
                name = candidate
                break

    # Fallback: lines at ~15-23% height that contain Arabic words
    if not name:
        header_lines = [l for l in lines if 0.14 < l[2] < 0.25 and
                        any('\u0600' <= c <= '\u06FF' for c in l[0])]
        noise = {'claim', 'form', 'لايف', 'للخدمات', 'الطبية',
                 'life', 'healthcare', 'اسم', 'المريض','مقدم','الخدمة'}
        candidates = []
        for l in header_lines:
            clean = " ".join(t for t in l[0].split()
                             if t.lower() not in noise and len(t) > 1)
            if clean:
                candidates.append(clean)
        name = " ".join(candidates[:2]).strip()  # type: ignore

    # ── Date ─────────────────────────────────────────────────────────────────
    date = ""
    date_patterns = [
        re.compile(r'\b(\d{4}[/\-]\d{1,2}[/\-]\d{1,2})\b'),
        re.compile(r'\b(\d{1,2}[/\-]\d{1,2}[/\-]\d{4})\b'),
        re.compile(r'\b(\d{2}[/\-]\d{1,2}[/\-]\d{2})\b'),
    ]
    for pat in date_patterns:
        m = pat.search(all_norm)
        if m:
            date = m.group(1)
            break

    # ── Patient ID ────────────────────────────────────────────────────────────
    patient_id = ""
    # Life form claim ID: 7 digits starting with 05XXXXX
    life_id = re.search(r'\b(0[45678]\d{5})\b', all_norm)
    if life_id:
        patient_id = life_id.group(1)
    else:
        # رقم الوثيقة or رقم الكارت — usually 7-10 digits
        doc_id = re.search(r'\b(\d{7,10})\b', all_norm)
        if doc_id:
            patient_id = doc_id.group(1)

    # ── Stamps ────────────────────────────────────────────────────────────────
    # Stamp is usually in the bottom 20% of the form
    stamp_lines = [l[0] for l in lines if l[2] > 0.78]
    stamp = " ".join(stamp_lines).strip()
    # Also look for doctor name pattern الدكتور / Dr.
    dr_match = re.search(r'((?:الدكتور|Dr\.?)\s*[/\s]?\s*.{3,40})', all_text)
    if dr_match:
        stamp = dr_match.group(1).strip()

    # ── Medications (bonus field) ─────────────────────────────────────────────
    meds_lines = []
    in_meds = False
    for l in lines:
        txt = l[0]
        if 'MEDICATIONS' in txt.upper() or 'الأدوية' in txt or 'MEDICATION' in txt.upper():
            in_meds = True
            continue
        if in_meds and l[2] > 0.55:  # meds usually at bottom half
            if re.match(r'^\s*\d+\.', txt) or re.search(r'\d+\s*mg', txt, re.I):
                meds_lines.append(txt.strip())
        if in_meds and l[2] > 0.82:
            break  # stop before stamp area
    medications = "; ".join(meds_lines) if meds_lines else ""

    return {
        'patient_name': name,
        'date':         date,
        'patient_id':   patient_id,
        'stamps':       stamp,
        'medications':  medications,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────
def run():
    SUPPORTED = {'.jpg', '.jpeg', '.png'}
    form_files = sorted([
        f for f in os.listdir(BATCH_DIR)
        if os.path.splitext(f)[1].lower() in SUPPORTED
        and f.startswith('form_')
    ])

    if not form_files:
        print(f"[ERROR] No form_*.jpg files found in {BATCH_DIR}")
        sys.exit(1)

    print(f"\n[batch] Processing {len(form_files)} forms in {BATCH_DIR}\n")

    records = []
    for fname in form_files:
        path = os.path.join(BATCH_DIR, fname)
        print(f"\n→ {fname}")
        try:
            img   = cv2.imread(path)
            img_h = img.shape[0]
            results = ocr_full_page(path)
            fields  = extract_fields(results, img_h)

            print(f"  patient_name : {fields['patient_name']}")
            print(f"  date         : {fields['date']}")
            print(f"  patient_id   : {fields['patient_id']}")
            print(f"  stamps       : {fields['stamps'][:70]}")
            print(f"  medications  : {fields['medications'][:70]}")

            records.append({
                'filename':     fname,
                'patient_name': fields['patient_name'],
                'date':         fields['date'],
                'patient_id':   fields['patient_id'],
                'stamps':       fields['stamps'],
                'medications':  fields['medications'],
                'processed_at': datetime.now().isoformat(timespec='seconds'),
            })
        except Exception as e:
            print(f"  [ERROR] {e}")
            records.append({'filename': fname, 'patient_name': '', 'date': '',
                            'patient_id': '', 'stamps': '', 'medications': '',
                            'processed_at': datetime.now().isoformat(timespec='seconds')})

    # Write CSV
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    fieldnames = ['filename', 'patient_name', 'date', 'patient_id',
                  'stamps', 'medications', 'processed_at']
    with open(OUTPUT_CSV, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)

    print(f"\n{'='*60}")
    print(f"  Done! {len(records)} forms processed.")
    print(f"  CSV  → {OUTPUT_CSV}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    run()
