"""
text_reader.py
--------------
OCR-based text extraction layer with Arabic language support.

Pipeline: Google Vision (optional) -> Arabic CRNN (weights/arabic_ocr) -> EasyOCR -> Tesseract.
Pass raw RGB crops alongside enhanced crops so the CRNN sees the same domain as training.
"""

import re
import numpy as np  # type: ignore
import cv2  # type: ignore
import torch  # type: ignore
from typing import cast, Dict, Tuple, Any, List, Optional
import os

# Arabic-specific helpers
from src.arabic_preprocess import (  # type: ignore
    enhance_arabic_crop,
    enhance_arabic_stamp,
    normalize_arabic_digits,
    extract_arabic_name,
    extract_arabic_date,
    extract_arabic_id,
)

# Google Vision API (primary engine — best Arabic accuracy)
from src.vision_ocr import get_vision_ocr, VISION_AVAILABLE  # type: ignore
from src.arabic_crnn_infer import get_arabic_crnn_engine  # type: ignore
from src.arabic_preprocess import arabic_word_count, CLAIM_FORM_ZONES  # type: ignore

# ── Try to import fallback OCR engines ──────────────────────────────────────
try:
    import easyocr  # type: ignore
    _EASY_READER = None
    EASYOCR_AVAILABLE = True
except ImportError:
    EASYOCR_AVAILABLE = False
    print("[text_reader] easyocr not installed")

try:
    import pytesseract  # type: ignore
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False
    print("[text_reader] pytesseract not installed — will use easyocr only")


# ─────────────────────────────────────────────────────────────────────────────
# OCR Engine wrappers
# ─────────────────────────────────────────────────────────────────────────────
def _get_easy_reader():
    global _EASY_READER
    if _EASY_READER is None:
        gpu_val = torch.cuda.is_available()
        _EASY_READER = easyocr.Reader(['ar', 'en'], gpu=gpu_val)
    return _EASY_READER


def ocr_vision(crop_rgb: np.ndarray) -> Tuple[str, float]:
    """
    Google Vision API OCR — primary engine.
    Returns (text, confidence). Falls back gracefully if not configured.
    """
    vision = get_vision_ocr()
    if vision is None:
        return "", 0.0
    return vision.read_crop(crop_rgb)


def ocr_easyocr(crop_rgb: np.ndarray) -> Tuple[str, float]:
    """Run easyocr (Arabic-first). Returns (text, confidence)."""
    if not EASYOCR_AVAILABLE or crop_rgb is None or crop_rgb.size == 0:
        return "", 0.0
    reader = _get_easy_reader()
    try:
        results = reader.readtext(
            crop_rgb, detail=1, paragraph=False,
            text_threshold=0.35, low_text=0.22, link_threshold=0.22,
        )
    except Exception as e:
        print(f"    [easyocr warn] {e}")
        return "", 0.0
    if not results:
        return "", 0.0
    valid = [(r[1], r[2]) for r in results if r[2] > 0.08]
    if not valid:
        return "", 0.0
    text = " ".join(v[0] for v in valid)
    conf = float(np.mean([v[1] for v in valid]))
    return text.strip(), conf


def _degenerate_crnn_text(text: str) -> bool:
    """
    Detect CTC collapse / domain-mismatch garbage (repeated fragments, tiny alphabet).
    Full-page zones often break line-trained CRNN; fall back to EasyOCR.
    """
    t = "".join(text.split())
    if not t:
        return True
    n = len(t)
    u = len(set(t))
    if n >= 8 and u <= 4:
        return True
    if n >= 12 and (u / n) < 0.12:
        return True
    # Same 2-char block repeated many times
    if n >= 10:
        for i in range(n - 1):
            big = t[i : i + 2]
            if t.count(big) * 2 >= n * 0.6:
                return True
    return False


def _digit_hits(s: str) -> int:
    return sum(1 for c in s if c.isdigit() or c in "٠١٢٣٤٥٦٧٨٩")


def _merge_fullpage_and_pipeline(
    t_pipe: str,
    c_pipe: float,
    t_fp: str,
    c_fp: float,
    field: str,
) -> Tuple[str, float]:
    """Prefer full-page Vision zone text when it clearly wins on digits or Arabic content."""
    a, b = t_pipe.strip(), t_fp.strip()
    if not b:
        return t_pipe, c_pipe
    if not a:
        return t_fp, c_fp

    if field in ("date", "id"):
        da, db = _digit_hits(a), _digit_hits(b)
        if db > da + 1:
            return t_fp, max(c_pipe, c_fp)
        if da > db + 1:
            return t_pipe, c_pipe

    na, nb = arabic_word_count(a), arabic_word_count(b)
    if nb > na + 1 and len(b) > 3:
        return t_fp, max(c_pipe, c_fp)
    if na > nb + 1 and len(a) > 3:
        return t_pipe, c_pipe

    if len(b) > len(a) * 1.2 and c_fp >= c_pipe - 0.12:
        return t_fp, max(c_pipe, c_fp)
    if len(a) > len(b) * 1.2 and c_pipe >= c_fp - 0.12:
        return t_pipe, c_pipe

    return (t_fp, c_fp) if c_fp > c_pipe + 0.03 else (t_pipe, c_pipe)


def ocr_tesseract(crop_rgb: np.ndarray) -> Tuple[str, float]:
    """Run pytesseract with Arabic+English config."""
    if not TESSERACT_AVAILABLE or crop_rgb is None or crop_rgb.size == 0:
        return "", 0.0
    gray = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if h < 80:
        gray = cv2.resize(gray, (w * 3, h * 3),
                          interpolation=cv2.INTER_LANCZOS4)
    binary = cv2.adaptiveThreshold(gray, 255,
                                   cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                   cv2.THRESH_BINARY, 15, 5)
    config = '--oem 3 --psm 6 -l ara+eng'
    try:
        data = pytesseract.image_to_data(binary, config=config,
                                         output_type=pytesseract.Output.DICT)
        words = [w for w, c in zip(data['text'], data['conf'])
                 if w.strip() and int(c) > 20]
        confs = [int(c) for c in data['conf']
                 if c != '-1' and int(c) > 20]
        text = " ".join(words)
        conf = (sum(confs) / len(confs) / 100.0) if confs else 0.0
        return text.strip(), conf
    except Exception:
        return "", 0.0


def read_text_arabic(crop_enhanced: np.ndarray,
                     field: str = 'other',
                     raw_rgb: Optional[np.ndarray] = None,
                     skip_vision_crop: bool = False,
                     vision_zone_hint: Optional[Tuple[str, float]] = None) -> Tuple[str, float]:
    """
    Arabic-aware OCR pipeline:
      1. Google Vision API (raw / colour crop), unless skip_vision_crop (full-page path)
      2. Arabic CRNN (train_arabic_ocr weights — raw crop, dataset-style grayscale)
      3. EasyOCR (single pass of enhancement from raw — avoids double binarization)
      4. pytesseract (fallback)
    If vision_zone_hint is set (full-page zone assignment), merged with pipeline output.
    """
    if crop_enhanced is None or crop_enhanced.size == 0:
        return "", 0.0

    raw_src = raw_rgb if raw_rgb is not None else crop_enhanced

    if field == 'stamp':
        processed = enhance_arabic_stamp(raw_src)
    else:
        processed = enhance_arabic_crop(raw_src)

    # ── Tier 1: Google Vision API (crop) ─────────────────────────────────────
    text_vis, conf_vis = ("", 0.0)
    if not skip_vision_crop:
        text_vis, conf_vis = ocr_vision(raw_src)
    if (
        not skip_vision_crop
        and conf_vis >= 0.40
        and text_vis
        and len(str(text_vis).strip()) > 1
    ):
        text_preview = str(text_vis)[:60]  # type: ignore
        print(f"    [vision crop] '{text_preview}' (conf={conf_vis:.2f})")
        t_out, c_out = str(text_vis), float(conf_vis)
        if vision_zone_hint and vision_zone_hint[0].strip():
            t_out, c_out = _merge_fullpage_and_pipeline(
                t_out, c_out, vision_zone_hint[0], vision_zone_hint[1], field
            )
        return t_out, c_out

    # ── Tier 2: trained Arabic CRNN (matches train_arabic_ocr preprocessing) ─
    crnn_text, crnn_conf = "", 0.0
    eng = get_arabic_crnn_engine()
    if eng is not None:
        crnn_text, crnn_conf = eng.read_crop(raw_src)
        if crnn_text.strip():
            preview = crnn_text.strip()[:60]
            try:
                print(f"    [arabic CRNN] '{preview}' (conf={crnn_conf:.2f})")
            except UnicodeEncodeError:
                print(f"    [arabic CRNN] (conf={crnn_conf:.2f})")

    # ── Tier 3: EasyOCR ───────────────────────────────────────────────────────
    text_easy, conf_easy = ocr_easyocr(processed)
    if not text_easy or conf_easy < 0.12:
        text_easy2, conf_easy2 = ocr_easyocr(raw_src)
        if conf_easy2 > conf_easy:
            text_easy, conf_easy = text_easy2, conf_easy2

    # ── Tier 4: Tesseract ─────────────────────────────────────────────────────
    text_tess, conf_tess = ocr_tesseract(processed)

    def pick_best() -> Tuple[str, float]:
        ct = crnn_text.strip()
        et = text_easy.strip()
        tt = text_tess.strip()
        crnn_ok = bool(ct and not _degenerate_crnn_text(crnn_text))

        # Date / ID: favour text that actually contains digits
        if field == "date" or field == "id":
            d_cr = _digit_hits(ct) if crnn_ok else 0
            d_ez = _digit_hits(et)
            if d_ez > d_cr + 1 and et and conf_easy >= 0.08:
                return text_easy, conf_easy
            if d_cr > d_ez + 1 and crnn_ok and crnn_conf >= 0.12:
                return ct, min(0.95, crnn_conf)

        # Prefer non-degenerate CRNN when EasyOCR is weak or CRNN has clearer Arabic
        if crnn_ok and crnn_conf >= 0.10:
            if not et or conf_easy < 0.16:
                return ct, min(0.95, crnn_conf)
            n_ar_cr = arabic_word_count(crnn_text)
            n_ar_ez = arabic_word_count(text_easy)
            if n_ar_cr > n_ar_ez + 1 or (n_ar_cr >= n_ar_ez and len(ct) > len(et) * 1.1):
                if crnn_conf + 0.05 >= conf_easy:
                    return ct, min(0.95, crnn_conf)

        if et and conf_easy >= 0.10 and len(et) > 1:
            return text_easy, conf_easy
        if tt and conf_tess > conf_easy and len(tt) > 1:
            return text_tess, conf_tess
        if ct and crnn_conf >= 0.06:
            return ct, min(0.95, crnn_conf)
        if et:
            return text_easy, conf_easy
        return tt, conf_tess

    t_pipe, c_pipe = pick_best()
    if vision_zone_hint and vision_zone_hint[0].strip():
        ht, hc = vision_zone_hint[0].strip(), float(vision_zone_hint[1])
        if hc >= 0.22 or len(ht) > 4:
            t_pipe, c_pipe = _merge_fullpage_and_pipeline(
                t_pipe, c_pipe, ht, hc, field
            )
            try:
                print(f"    [vision full-page merge] field={field} -> '{t_pipe[:55]}'")
            except UnicodeEncodeError:
                print(f"    [vision full-page merge] field={field}")
    return t_pipe, c_pipe


# ─────────────────────────────────────────────────────────────────────────────
# Stamp keyword list (Arabic + English — expanded for Life Healthcare forms)
# ─────────────────────────────────────────────────────────────────────────────
_STAMP_KEYWORDS = {
    # English
    'clinic', 'hospital', 'medical', 'centre', 'center', 'dr',
    'apex', 'life', 'care', 'health', 'healthcare', 'royal',
    'endocrinology', 'internal', 'dental', 'laborator', 'lic',
    'salam', 'alsalam', 'primary', 'accredited',
    # Arabic
    '\u0645\u0633\u062a\u0634\u0641\u0649',  # مستشفى
    '\u0645\u0633\u062a\u0634\u0641\u064a',  # مستشفي
    '\u0639\u064a\u0627\u062f\u0629',        # عيادة
    '\u0637\u0628',                          # طب
    '\u0635\u062d\u064a',                   # صحي
    '\u0645\u0631\u0643\u0632',             # مركز
    '\u0645\u062e\u062a\u0628\u0631',       # مختبر
    '\u0627\u0644\u0633\u0644\u0627\u0645', # السلام
    '\u0627\u0644\u0645\u0644\u0643\u064a', # الملكي
    '\u062a\u0639\u0627\u0642\u062f\u0627\u062a', # تعاقدات
    'centet', 'center',
}


def extract_stamp_text(raw: str) -> str:
    """Return stamp text, accepting it if any stamp keyword is found."""
    lower = raw.lower()
    if any(kw in lower for kw in _STAMP_KEYWORDS):
        return raw.strip()
    # also accept if Arabic text is present (stamps are often Arabic-only)
    arabic_words = re.findall(r'[\u0600-\u06FF]{3,}', raw)
    if arabic_words:
        return raw.strip()
    return raw.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Public API: TextReaderModel (Arabic-enhanced)
# ─────────────────────────────────────────────────────────────────────────────
class TextReaderModel:
    """
    Wraps Arabic-aware OCR + post-processing to read extracted field crops.
    """

    def read_field_crop(self, field: str,
                        crop_enhanced: np.ndarray,
                        raw_crop: Optional[np.ndarray] = None,
                        skip_vision_crop: bool = False,
                        vision_zone_hint: Optional[Tuple[str, float]] = None) -> Tuple[str, float]:
        """
        Arabic-enhanced OCR + post-process a single field crop.
        raw_crop: unprocessed RGB from the page (for CRNN + Vision); optional.
        vision_zone_hint: text+conf from full-page Vision zone assignment.
        Returns (clean_text, confidence).
        """
        raw, conf = read_text_arabic(
            crop_enhanced,
            field=field,
            raw_rgb=raw_crop,
            skip_vision_crop=skip_vision_crop,
            vision_zone_hint=vision_zone_hint,
        )

        # Apply Arabic-specific post-processing per field
        if field == 'name':
            text = extract_arabic_name(raw)
            if not text.strip() and raw and raw.strip():
                r = raw.strip()
                ar = len(re.findall(r'[\u0600-\u06FF]', r))
                dig = sum(c.isdigit() for c in r)
                if ar >= 2 and dig < max(4, len(r) // 3):
                    text = normalize_arabic_digits(r)[:160]
        elif field == 'date':
            text = extract_arabic_date(raw)
        elif field == 'id':
            text = extract_arabic_id(raw)
        elif field == 'stamp':
            text = extract_stamp_text(raw)
        else:
            text = normalize_arabic_digits(raw).strip()

        return text, conf

    def read_fields(self, crops: Dict[str, np.ndarray],
                    raw_crops: Optional[Dict[str, np.ndarray]] = None,
                    full_page_rgb: Optional[np.ndarray] = None,
                    zones: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Read all field crops with Arabic-aware OCR.
        crops: enhanced (binarized) dict from crop_with_zones, or any crops dict.
        raw_crops: optional parallel dict of raw RGB zones for CRNN / Vision.
        full_page_rgb: if set and Vision is configured, one full-page OCR assigns
          words to zones (usually improves Arabic accuracy vs crops alone).

        Returns dict: {patient_name, date, patient_id, stamps}
        Each value: {text: str, confidence: float}
        """
        zones = zones or CLAIM_FORM_ZONES
        zone_hints: Dict[str, Tuple[str, float]] = {}
        vision = get_vision_ocr()
        if full_page_rgb is not None and vision is not None:
            try:
                zone_hints = vision.read_zones_from_full_page(full_page_rgb, zones)
                n_hit = sum(1 for k in zones if zone_hints.get(k, ("", 0.0))[0].strip())
                if n_hit:
                    print(f"[text_reader] Full-page Vision: words assigned in {n_hit}/{len(zones)} zones")
            except Exception as e:
                print(f"[text_reader][WARN] full-page Vision failed: {e}")

        result = {}
        field_map = {
            'name':  'patient_name',
            'date':  'date',
            'id':    'patient_id',
            'stamp': 'stamps',
        }
        for field_key, out_key in field_map.items():
            crop = crops.get(field_key)
            if crop is None or crop.size == 0:
                result[out_key] = {'text': '', 'confidence': 0.0}
                continue
            raw = raw_crops.get(field_key) if raw_crops else None
            hint = zone_hints.get(field_key, ("", 0.0))
            skip_vis = bool(hint[0].strip())
            text_val, conf_val = self.read_field_crop(
                field_key,
                crop,
                raw_crop=raw,
                skip_vision_crop=skip_vis,
                vision_zone_hint=hint if hint[0] else None,
            )
            clean_text = str(text_val)
            result[out_key] = {'text': clean_text, 'confidence': round(float(conf_val), 3)}  # type: ignore
            try:
                print(f"  [{out_key}] '{clean_text[:70]}' (conf={conf_val:.2f})")  # type: ignore
            except UnicodeEncodeError:
                print(f"  [{out_key}] [Arabic Text - Encoding Hidden] (conf={conf_val:.2f})")

        return result
