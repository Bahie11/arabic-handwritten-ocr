"""
arabic_preprocess.py
--------------------
Arabic-specific image preprocessing for medical claim forms.

Steps applied to field crops before OCR:
  1. Upscale to minimum resolution
  2. Convert to grayscale
  3. Adaptive thresholding (handles shadows, uneven lighting)
  4. Morphological dilation to connect Arabic letter strokes
  5. Bilateral filter to reduce noise while preserving edges
  6. Invert if background is dark (Arabic OCR needs black-on-white)

Also provides Arabic text direction handling and post-processing helpers.
"""

import re
import cv2  # type: ignore
import numpy as np  # type: ignore
from typing import Optional, Any, Dict, List, Tuple, cast


# ─────────────────────────────────────────────────────────────────────────────
# Core enhancement for Arabic handwritten / printed text
# ─────────────────────────────────────────────────────────────────────────────
def enhance_arabic_crop(crop_rgb: np.ndarray,
                        min_h: int = 120,
                        min_w: int = 600) -> np.ndarray:
    """
    Enhance an RGB crop for Arabic OCR.
    Returns enhanced RGB image (easyocr expects RGB or BGR).
    """
    if crop_rgb is None or crop_rgb.size == 0:
        return crop_rgb

    h, w = crop_rgb.shape[:2]

    # 1. Upscale if too small
    scale = max(min_h / max(h, 1), min_w / max(w, 1), 1.0)
    if scale > 1.0:
        new_h, new_w = int(h * scale), int(w * scale)
        crop_rgb = cv2.resize(crop_rgb, (new_w, new_h),
                              interpolation=cv2.INTER_LANCZOS4)

    # 2. Convert to grayscale
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)

    # 3. Bilateral filter — reduce Gaussian noise while keeping edges sharp
    gray = cv2.bilateralFilter(gray, d=9, sigmaColor=75, sigmaSpace=75)

    # 4. CLAHE contrast enhancement
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)

    # 5. Adaptive threshold — handles shadows from hand-held photos
    binary = cv2.adaptiveThreshold(
        gray, 255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        blockSize=31,
        C=10,
    )

    # 6. Check if background is dark; invert if so (OCR needs white bg)
    white_px = np.sum(binary == 255)
    black_px = np.sum(binary == 0)
    if black_px > white_px:
        binary = cv2.bitwise_not(binary)

    # 7. Morphological closing — connects Arabic letter fragments
    #    Arabic has many small dots (ن، ق، ب ...) that can break apart
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=1)

    # 8. Convert back to RGB for easyocr
    enhanced_rgb = cv2.cvtColor(binary, cv2.COLOR_GRAY2RGB)
    return enhanced_rgb


def enhance_arabic_stamp(crop_rgb: np.ndarray) -> np.ndarray:
    """
    Special enhancement for stamp/seal regions.
    Stamps often have circular borders and blue ink — we isolate the blue channel.
    """
    if crop_rgb is None or crop_rgb.size == 0:
        return crop_rgb

    h, w = crop_rgb.shape[:2]
    # Upscale stamps
    if h < 200 or w < 300:
        scale = max(200 / max(h, 1), 300 / max(w, 1))
        new_h, new_w = int(h * scale), int(w * scale)
        crop_rgb = cv2.resize(crop_rgb, (new_w, new_h),
                              interpolation=cv2.INTER_LANCZOS4)

    # Extract blue channel (Arabic stamps often use blue ink)
    hsv = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2HSV)
    # Blue range in HSV
    blue_mask = cv2.inRange(hsv, (100, 40, 40), (140, 255, 255))
    # Purple/dark blue range
    dark_mask  = cv2.inRange(hsv, (110, 20, 20), (160, 255, 200))
    combined_mask = cv2.bitwise_or(blue_mask, dark_mask)

    # If enough blue pixels → use masked version (better contrast for stamp text)
    if np.sum(combined_mask > 0) > 200:
        blue_enhanced = cv2.bitwise_and(crop_rgb, crop_rgb, mask=combined_mask)
        gray = cv2.cvtColor(blue_enhanced, cv2.COLOR_RGB2GRAY)
        _, binary = cv2.threshold(gray, 30, 255, cv2.THRESH_BINARY_INV)
        if np.sum(binary > 0) > 100:
            return cv2.cvtColor(binary, cv2.COLOR_GRAY2RGB)

    # Fallback to standard Arabic enhancement
    return enhance_arabic_crop(crop_rgb, min_h=150, min_w=300)


# ─────────────────────────────────────────────────────────────────────────────
# Form-specific crop zone definitions for Life Healthcare claim forms
# ─────────────────────────────────────────────────────────────────────────────
# Zones are defined as (y_start_frac, y_end_frac, x_start_frac, x_end_frac)
# Calibrated from the real Life Healthcare claim form images.

CLAIM_FORM_ZONES: Dict[str, Dict[str, Any]] = {
    # اسم المريض — Patient Name: right side of the header strip
    # Appears just below "Claim Form" title, right half of the page
    'name': {
        'y': (0.155, 0.230),
        'x': (0.35, 1.00),
        'label_ar': 'اسم المريض',
    },
    # تاريخ الكشف — Examination Date: left side, second header row
    'date': {
        'y': (0.220, 0.285),
        'x': (0.00, 0.50),
        'label_ar': 'تاريخ الكشف',
    },
    # رقم الكارت / Insurance ID: center header area, claim number row
    'id': {
        'y': (0.130, 0.185),
        'x': (0.25, 0.75),
        'label_ar': 'رقم الكارت',
    },
    # Stamp / Hospital Seal: bottom of form
    'stamp': {
        'y': (0.72, 0.95),
        'x': (0.20, 0.80),
        'label_ar': 'ختم المستشفى',
    },
}


def _zone_crops_raw(rgb_np: np.ndarray,
                    zones: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Extract RGB sub-images per zone (no enhancement)."""
    h, w = rgb_np.shape[:2]
    raw: Dict[str, np.ndarray] = {}
    for field, zone in zones.items():
        y1 = max(0, int(zone['y'][0] * h))
        y2 = min(h, int(zone['y'][1] * h))
        x1 = max(0, int(zone['x'][0] * w))
        x2 = min(w, int(zone['x'][1] * w))
        raw[field] = rgb_np[y1:y2, x1:x2].copy()
    return raw


def _enhance_field_crop(field: str, crop: np.ndarray) -> np.ndarray:
    if crop.size == 0:
        return crop
    if field == 'stamp':
        return enhance_arabic_stamp(crop)
    return enhance_arabic_crop(crop)


def crop_with_zones(rgb_np: np.ndarray,
                    zones: Optional[Dict[str, Any]] = None,
                    enhance: bool = True) -> Dict[str, np.ndarray]:
    """
    Crop the full-page form image using the calibrated zone map.
    Returns dict: field_key → RGB crop (optionally enhanced for OCR).
    """
    if zones is None:
        zones = CLAIM_FORM_ZONES
    raw = _zone_crops_raw(rgb_np, zones)
    if not enhance:
        return raw
    return {k: _enhance_field_crop(k, v) for k, v in raw.items()}


def crop_with_zones_separate(rgb_np: np.ndarray,
                             zones: Optional[Dict[str, Any]] = None,
                             enhance: bool = True) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """
    Same as crop_with_zones but returns (raw_rgb_crops, enhanced_crops).

    Raw crops match scanner/photo pixels — use for Arabic CRNN and Vision API.
    Enhanced crops are binarized / upscaled — use for EasyOCR / Tesseract.
    """
    if zones is None:
        zones = CLAIM_FORM_ZONES
    raw = _zone_crops_raw(rgb_np, zones)
    if not enhance:
        return raw, {k: v.copy() for k, v in raw.items()}
    enhanced = {k: _enhance_field_crop(k, v) for k, v in raw.items()}
    return raw, enhanced


# ─────────────────────────────────────────────────────────────────────────────
# Arabic text post-processing
# ─────────────────────────────────────────────────────────────────────────────
# Arabic Unicode range: \u0600–\u06FF
_ARABIC_RE   = re.compile(r'[\u0600-\u06FF]+')
# Arabic-Indic digits: ٠١٢٣٤٥٦٧٨٩ (U+0660–U+0669)
_AR_DIGIT_RE = re.compile(r'[\u0660-\u0669]+')
_EN_DIGIT_RE = re.compile(r'\d+')


def arabic_word_count(text: str) -> int:
    """Count Arabic-script words in text."""
    return len(_ARABIC_RE.findall(text))


def normalize_arabic_digits(text: str) -> str:
    """Convert Arabic-Indic digits (٠١٢) to Western digits (012)."""
    mapping = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
    return text.translate(mapping)


def extract_arabic_name(raw: str) -> str:
    """
    Extract the most likely patient name from raw OCR text.
    Prioritises Arabic words, falls back to any alphabetic tokens.
    Removes form header words (Claim Form, لايف, etc.).
    """
    NOISE_WORDS = {
        'claim', 'form', 'كيف', 'لايف', 'للخدمات', 'الطبية',
        'life', 'healthcare', 'lfc', 'lfe', 'lff', '\u0644\u0627\u064a\u0641',
        'اسم', 'المريض', 'مقدم', 'الخدمة', 'تاريخ', 'الكشف',
        'رقم', 'الكارت', 'كارت', 'card', 'id', 'no', 'number',
    }
    # Normalise Arabic digits to numbers
    text = normalize_arabic_digits(raw)

    tokens = text.split()
    # Filter: keep tokens that are mostly alphabetic and not noise
    clean: List[str] = []
    for tok in tokens:
        lower = tok.lower().strip('.,;:()[]')
        if lower in NOISE_WORDS:
            continue
        # Keep Arabic words or English words, skip pure numbers/symbols
        is_arabic = bool(_ARABIC_RE.search(tok))
        is_alpha  = any(c.isalpha() for c in tok)
        # Single Arabic letters are valid (short fields); Latin single chars are usually noise
        if (is_arabic or is_alpha) and (is_arabic or len(tok) > 1):
            clean.append(tok)

    # A patient name is typically 2-5 tokens
    name_tokens = clean[:5]  # type: ignore
    return " ".join(cast(List[str], name_tokens)).strip()  # type: ignore


def extract_arabic_date(raw: str) -> str:
    """
    Extract date from text containing Arabic-Indic or Western digits.
    Converts Arabic digits first.
    """
    text = normalize_arabic_digits(raw)
    compact = re.sub(r'\s+', '', text)
    patterns = [
        re.compile(r'\b(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})\b'),
        re.compile(r'\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{4})\b'),
        re.compile(r'\b(\d{1,2}[-/.]\d{1,2}[-/.]\d{2})\b'),
        re.compile(r'(\d{1,2}\s*[-/.،,]\s*\d{1,2}\s*[-/.،,]\s*\d{2,4})'),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            return re.sub(r'\s+', '', m.group(1)).replace(',', '/').replace('،', '/')
    m8 = re.search(r'\b(20\d{6}|19\d{6})\b', compact)
    if m8:
        s = m8.group(1)
        return f"{s[:4]}/{s[4:6]}/{s[6:8]}"
    return text.strip()


def extract_arabic_id(raw: str) -> str:
    """
    Extract insurance/patient ID from OCR text.
    The Life form has IDs like: 0579604, 0483241, 0584991
    Pattern: 7-digit number starting with 0
    """
    text = normalize_arabic_digits(raw)
    compact = re.sub(r'[\s\u200c\u200f\-_.]', '', text)
    life_id = re.search(r'(0[4-9]\d{5})', compact)
    if life_id:
        return life_id.group(1)
    life_id2 = re.search(r'\b(0\d{6})\b', text)
    if life_id2:
        return life_id2.group(1)
    all_nums = re.findall(r'\d{6,14}', compact)
    if all_nums:
        return max(all_nums, key=len)
    return raw.strip()
