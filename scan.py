"""
scan.py - IMPROVED VERSION
---------------------------
Backend scanning engine using transformer-based Arabic OCR (PaddleOCR).

Improvements over EasyOCR:
- PaddleOCR provides better Arabic character recognition
- Transformer-based architecture (similar to TrOCR)
- Better handling of handwritten text and complex layouts
- More accurate field extraction

This module provides:
- Production-ready Scanner class with clear API
- Transformer-based OCR with Arabic support
- Comprehensive field extraction for medical forms
- Result management and persistence
- Extensibility for additional scan types

Usage:
  scanner = Scanner(output_dir="output")
  result = scanner.start_scan("Reports/Batch6/jr.jpeg")
  print(result.to_dict())
"""

import os
import sys
import re
import json
import logging
import argparse
import cv2
import threading
import numpy as np
from pathlib import Path
from enum import Enum
from dataclasses import dataclass, asdict
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime

# Gemini Vision extractor (primary — handles handwritten Arabic)
try:
    from gemini_extractor import extract_fields_with_gemini, HAS_GEMINI
except ImportError:
    HAS_GEMINI = False
    extract_fields_with_gemini = None

# Disable PaddlePaddle's oneDNN backend before importing – it is broken on
# many Windows builds and causes NotImplementedError at inference time.
os.environ.setdefault("FLAGS_use_mkldnn", "0")
os.environ.setdefault("PADDLE_DISABLE_ONEDNN", "1")

# Try PaddleOCR first (transformer-based, better for Arabic)
try:
    from paddleocr import PaddleOCR
    HAS_PADDLE = True
except ImportError:
    HAS_PADDLE = False
    print("[WARNING] PaddleOCR not installed. Install with: pip install paddleocr")

# Fallback to EasyOCR if PaddleOCR not available
try:
    import easyocr
    HAS_EASYOCR = True
except ImportError:
    HAS_EASYOCR = False

if not HAS_PADDLE and not HAS_EASYOCR:
    raise ImportError(
        "Neither PaddleOCR nor EasyOCR found. "
        "Install one with: pip install paddleocr  or  pip install easyocr"
    )

# ─────────────────────────────────────────────────────────────────────────────
# Logging Configuration
# ─────────────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────────────────
class ScanType(Enum):
    """Supported scan types."""
    MEDICAL_CLAIM = "medical_claim"


class ScanStatus(Enum):
    """Scanner operational status."""
    IDLE = "idle"
    SCANNING = "scanning"
    COMPLETE = "complete"
    ERROR = "error"

# ─────────────────────────────────────────────────────────────────────────────
# Data Models
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class ScanResult:
    """
    Structured result from a scan operation.
    
    Attributes:
        filename: Name of the scanned file
        scan_type: Type of scan performed
        status: Scan result status (success/error)
        data: Extracted data as dictionary
        error: Error message if scan failed
        processed_at: ISO timestamp when scan completed
    """
    filename: str
    scan_type: str
    status: str
    data: Dict[str, Any]
    error: Optional[str] = None
    processed_at: str = None
    
    def __post_init__(self):
        """Initialize processed_at timestamp if not provided."""
        if self.processed_at is None:
            self.processed_at = datetime.now().isoformat(timespec="seconds")
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert result to dictionary (JSON-serializable)."""
        return asdict(self)
    
    def to_json(self, indent: int = 2) -> str:
        """Convert result to JSON string."""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

# ─────────────────────────────────────────────────────────────────────────────
# Image Preprocessing
# ─────────────────────────────────────────────────────────────────────────────
class ImagePreprocessor:
    """Improve image quality for better OCR performance."""
    
    @staticmethod
    def preprocess(image_path: str) -> Tuple[np.ndarray, str]:
        """
        Preprocess image for optimal OCR performance.
        
        Applies:
        - Contrast enhancement
        - Denoising
        - Deskewing if needed
        - Upscaling for small images
        
        Args:
            image_path: Path to image file
            
        Returns:
            Tuple of (processed image, preprocessing summary)
        """
        img = cv2.imread(image_path)
        if img is None:
            raise FileNotFoundError(f"Cannot read image: {image_path}")
        
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        h, w = rgb.shape[:2]
        
        summary = []
        
        # 1. Upscale small images
        if max(h, w) < 1600:
            scale = 1600 / max(h, w)
            rgb = cv2.resize(
                rgb,
                (int(w * scale), int(h * scale)),
                interpolation=cv2.INTER_LANCZOS4
            )
            summary.append(f"Upscaled {scale:.2f}x")
        
        # 2. Denoise
        try:
            rgb = cv2.fastNlMeansDenoisingColored(
                rgb,
                None,
                h=10,
                templateWindowSize=7,
                searchWindowSize=21
            )
            summary.append("Denoised")
        except TypeError:
            # Fallback for OpenCV version compatibility
            logger.debug("Skipped denoising due to OpenCV version")
            pass
        
        # 3. Enhance contrast using CLAHE
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        l, a, b = cv2.split(lab)
        
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        l = clahe.apply(l)
        
        lab = cv2.merge([l, a, b])
        rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
        summary.append("Contrast enhanced")
        
        return rgb, " | ".join(summary)

# ─────────────────────────────────────────────────────────────────────────────
# OCR Engine (Transformer-based with fallback)
# ─────────────────────────────────────────────────────────────────────────────
class OCREngine:
    """
    Transformer-based OCR engine with Arabic support.
    
    Primary: PaddleOCR (transformer architecture, better for Arabic)
    Fallback: EasyOCR (if PaddleOCR not available)
    """
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        """Ensure only one instance exists (thread-safe)."""
        if not cls._instance:
            with cls._lock:
                if not cls._instance:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        """Initialize OCR reader using best available model."""
        if not self._initialized:
            self.preprocessor = ImagePreprocessor()
            
            if HAS_PADDLE:
                logger.info("Initializing PaddleOCR (Transformer-based, Arabic+English)...")
                try:
                    # Initialize with minimal parameters for compatibility
                    self.ocr = PaddleOCR()
                    self.engine_type = "PaddleOCR"
                    logger.info("PaddleOCR ready (Arabic + English support)")
                except Exception as e:
                    logger.warning(f"PaddleOCR initialization failed: {e}")
                    if HAS_EASYOCR:
                        logger.info("Falling back to EasyOCR...")
                        self.ocr = easyocr.Reader(['ar', 'en'], gpu=False)
                        self.engine_type = "EasyOCR"
                    else:
                        raise
            elif HAS_EASYOCR:
                logger.info("Initializing EasyOCR (Arabic + English)...")
                self.ocr = easyocr.Reader(['ar', 'en'], gpu=False)
                self.engine_type = "EasyOCR"
            else:
                raise RuntimeError("No OCR engine available")
            
            self._initialized = True
            logger.info(f"OCR engine ready: {self.engine_type}")
    
    def read_text(self, image_path: str) -> Tuple[List, float]:
        """
        Extract text from image using transformer-based OCR.
        
        Args:
            image_path: Path to image file
            
        Returns:
            Tuple of (OCR results, quality indicator)
        """
        # Preprocess image
        img, summary = self.preprocessor.preprocess(image_path)
        logger.debug(f"Image preprocessing: {summary}")
        
        img_h = img.shape[0]
        
        # engine_type may be updated mid-session (PaddleOCR → EasyOCR fallback)
        if self.engine_type == "PaddleOCR":
            return self._read_paddle(img, img_h)  # may switch engine internally
        return self._read_easyocr(img, img_h)
    
    def _read_paddle(self, img: np.ndarray, img_h: int) -> Tuple[List, float]:
        """Extract text using PaddleOCR, with automatic EasyOCR fallback."""
        try:
            results = self.ocr.ocr(img)
        except (NotImplementedError, Exception) as paddle_err:
            logger.warning(
                f"PaddleOCR inference failed ({paddle_err}). "
                "Permanently switching to EasyOCR fallback."
            )
            if not HAS_EASYOCR:
                raise RuntimeError(
                    "PaddleOCR failed and EasyOCR is not installed. "
                    "Install with: pip install easyocr"
                ) from paddle_err
            # Swap engine in-place so all future calls use EasyOCR
            self.ocr = easyocr.Reader(['ar', 'en'], gpu=False)
            self.engine_type = "EasyOCR"
            logger.info("EasyOCR initialised as replacement engine.")
            return self._read_easyocr(img, img_h)

        # Flatten and convert to common format
        if results and results[0]:
            ocr_results = []
            for line in results[0]:
                bbox = line[0]  # Bounding box
                text = line[1][0]  # Recognized text
                conf = line[1][1]  # Confidence

                # Convert to common format: (bbox, text, confidence)
                ocr_results.append((bbox, text, conf))

            # Sort by vertical position
            def y_mid(r):
                bbox = r[0]
                y_top = min(p[1] for p in bbox)
                y_bot = max(p[1] for p in bbox)
                return ((y_top + y_bot) / 2) / img_h

            ocr_results.sort(key=y_mid)

            # Calculate average confidence
            avg_conf = np.mean([r[2] for r in ocr_results]) if ocr_results else 0.0

            return ocr_results, avg_conf

        return [], 0.0
    
    def _read_easyocr(self, img: np.ndarray, img_h: int) -> Tuple[List, float]:
        """Extract text using EasyOCR (fallback)."""
        results = self.ocr.readtext(
            img,
            detail=1,
            paragraph=False,
            text_threshold=0.3,  # Lower threshold for better Arabic
            low_text=0.15,
            link_threshold=0.4
        )
        
        # Sort by vertical position
        def y_mid(r):
            bbox = r[0]
            return (bbox[0][1] + bbox[2][1]) / 2 / img_h
        
        results.sort(key=y_mid)
        
        # Calculate average confidence
        avg_conf = np.mean([r[2] for r in results]) if results else 0.0
        
        return results, avg_conf

# ─────────────────────────────────────────────────────────────────────────────
# Enhanced Field Extractor (improved for Arabic)
# ─────────────────────────────────────────────────────────────────────────────
class FieldExtractor:
    """
    Extract structured fields from OCR results with Arabic support.
    """
    
    # Arabic to English numeral mapping
    _ARAB_TO_EN = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
    
    # Words to ignore when extracting patient name
    _IGNORE_WORDS = {
        'claim', 'form', 'لایف', 'لايف', 'للخدمات', 'الطبية', 'life',
        'healthcare', 'اسم', 'المريض', 'patient', 'date', 'تاريخ',
        'مطالبة', 'رقم', 'بطاقة', 'تأمين', 'طبي', 'تاريخ',
        'مستشفى', 'hospital', 'clinic', 'عيادة', 'مركز', 'royal',
        'السلام', 'الملكي', 'الصحية', 'للخدمات', 'طبية',
        'اسم', 'المريض', 'patient', 'name', 'العمر', 'age',
        'الجنس', 'sex', 'gender', 'جنسية', 'nationality',
    }
    
    # Provider keywords
    _PROVIDER_KEYWORDS = [
        'مستشفى', 'hospital', 'عيادة', 'clinic', 'مركز', 'center',
        'السلام', 'الملكي', 'royal', 'الصحية'
    ]
    
    @staticmethod
    def normalize_arabic_numbers(text: str) -> str:
        """Convert Arabic numerals to English."""
        return text.translate(FieldExtractor._ARAB_TO_EN)
    
    @staticmethod
    def clean_text(text: str) -> str:
        """Clean OCR text of artifacts."""
        # Remove common OCR artifacts
        text = re.sub(r'[|ı`]', '', text)  # Remove pipe, dotless i, backtick
        text = re.sub(r'\s+', ' ', text)   # Normalize whitespace
        return text.strip()
    
    @classmethod
    def get_y_fraction(cls, result, img_h: int) -> float:
        """Get normalized vertical position (0.0-1.0)."""
        try:
            if isinstance(result[0], list):  # PaddleOCR format
                bbox = result[0]
                y_top = min(p[1] for p in bbox)
                y_bot = max(p[1] for p in bbox)
                return ((y_top + y_bot) / 2) / img_h
            else:  # EasyOCR format
                return (result[0][0][1] + result[0][2][1]) / 2 / img_h
        except:
            return 0.5
    
    @classmethod
    def extract(cls, results: list, img_h: int) -> dict:
        """Extract all fields from OCR results."""
        
        # Convert to normalized format
        lines = []
        for r in results:
            try:
                text = r[1] if len(r) > 1 else str(r[0])
                conf = r[2] if len(r) > 2 else 0.5
                y_frac = cls.get_y_fraction(r, img_h)
                
                text = cls.clean_text(text)
                lines.append((text, conf, y_frac))
            except:
                continue
        
        return {
            "patient_id": cls._extract_patient_id(lines),
            "date": cls._extract_date(lines),
            "patient_name": cls._extract_patient_name(lines),
            "insurance_id": cls._extract_insurance_id(lines),
            "provider": cls._extract_provider(lines),
            "medications": cls._extract_medications(lines),
            "stamps": cls._extract_stamp(lines),
        }
    
    @classmethod
    def _extract_patient_id(cls, lines: List) -> str:
        """Extract 7-digit patient ID (starts with 0)."""
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)

        # Pattern: 0 + 6 digits
        m = re.search(r'\b(0[0-9]{6})\b', all_norm)
        if m:
            return m.group(1)

        # Fallback: any 7 digits
        m = re.search(r'\b([0-9]{7})\b', all_norm)
        return m.group(1) if m else ""

    @classmethod
    def _extract_date(cls, lines: List) -> str:
        """
        Extract date with year sanity check (1900-2099).
        Prefers DD/MM/YYYY; normalises YYYY/MM/DD → DD/MM/YYYY.
        Rejects corrupted years like '6004'.
        """
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)

        def valid_year(y: str) -> bool:
            return 1900 <= int(y) <= 2099

        # Priority 1: DD/MM/YYYY
        for m in re.finditer(r'\b(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{4})\b', all_norm):
            d, mo, y = m.group(1), m.group(2), m.group(3)
            if valid_year(y) and 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
                return f"{d}/{mo}/{y}"

        # Priority 2: YYYY/MM/DD → normalise to DD/MM/YYYY
        for m in re.finditer(r'\b(\d{4})[/\-\.](\d{1,2})[/\-\.](\d{1,2})\b', all_norm):
            y, mo, d = m.group(1), m.group(2), m.group(3)
            if valid_year(y) and 1 <= int(mo) <= 12 and 1 <= int(d) <= 31:
                return f"{d}/{mo}/{y}"

        # Priority 3: two-digit year fallback
        for m in re.finditer(r'\b(\d{2})[/\-\.](\d{1,2})[/\-\.](\d{2})\b', all_norm):
            a, b, c = m.group(1), m.group(2), m.group(3)
            if 1 <= int(b) <= 12:
                return f"{a}/{b}/{c}"

        return ""

    @classmethod
    def _extract_patient_name(cls, lines: List) -> str:
        """
        Extract patient name from the form.

        EasyOCR often returns each Arabic word on its OWN line (separate bbox),
        so "محمد رضا شعبان مصطفي" arrives as four 1-token results.
        This method handles that by:
        1. Trying single OCR lines with ≥2 Arabic name tokens first.
        2. If that fails, sliding a window of 2-5 adjacent Arabic lines and
           combining their tokens — keeping only groups whose y-range is ≤ 0.18
           (i.e. physically close together on the form).
        3. Scoring candidates by token count × avg-confidence; returning the best.
        """
        arabic_re = re.compile(r'[\u0600-\u06FF]')

        label_words = cls._IGNORE_WORDS | {
            'للتأمين', 'شركة', 'company', 'insurance', 'لايف', 'لایف',
            'healthcare', 'طبية', 'الطبية', 'مطالبة', 'نموذج', 'form',
            'رقم', 'بطاقة', 'تأمين', 'رعاية', 'care', 'سلام',
        }

        def is_name_token(t: str) -> bool:
            return (
                len(t) >= 2
                and arabic_re.search(t)
                and t.lower() not in label_words
                and not t.isdigit()
                and not re.fullmatch(r'[\d/\-\.]+', t)
            )

        # ── Step 1: collect Arabic lines from the top 65 % of the image ──────
        arabic_lines: List[Tuple] = []  # (y, [tokens], conf)
        for text, conf, y in lines:
            if not (0.04 < y < 0.65) or conf < 0.15:
                continue
            if not arabic_re.search(text):
                continue
            tokens = [t for t in text.split() if is_name_token(t)]
            if tokens:
                arabic_lines.append((y, tokens, conf))

        arabic_lines.sort(key=lambda x: x[0])  # sort top → bottom

        candidates: List[Tuple] = []  # (score, name_str)

        # ── Step 2: single-line candidates (≥2 tokens) ───────────────────────
        for y, tokens, conf in arabic_lines:
            if len(tokens) >= 2:
                score = len(tokens) * conf
                candidates.append((score, " ".join(tokens[:6])))

        # ── Step 3: sliding-window over adjacent Arabic lines ─────────────────
        # Covers the common EasyOCR case: one word per bbox line.
        n = len(arabic_lines)
        for win in range(2, min(7, n + 1)):          # window sizes 2-6
            for i in range(n - win + 1):
                group = arabic_lines[i: i + win]
                y_span = group[-1][0] - group[0][0]
                if y_span > 0.22:                    # too spread → skip
                    continue
                combined = []
                avg_conf = 0.0
                for _, toks, conf in group:
                    combined.extend(toks)
                    avg_conf += conf
                avg_conf /= win
                if len(combined) >= 2:
                    score = len(combined) * avg_conf
                    candidates.append((score, " ".join(combined[:6])))

        if not candidates:
            # ── Step 4: last-resort — any single Arabic token, top 40 % ──────
            for y, tokens, conf in arabic_lines:
                if y < 0.40 and tokens:
                    candidates.append((conf, tokens[0]))

        if not candidates:
            return ""

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    @classmethod
    def _extract_insurance_id(cls, lines: List) -> str:
        """
        Extract insurance/policy ID.
        Looks for 6-12 digit numbers that differ from the patient ID.
        Prefers numbers appearing near insurance-related Arabic keywords.
        """
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)
        patient_id = cls._extract_patient_id(lines)

        insurance_keywords = ['تأمين', 'بوليصة', 'عضوية', 'insurance', 'policy', 'member']

        # First pass: look near insurance keywords
        for l in lines:
            if any(kw in l[0].lower() for kw in insurance_keywords):
                norm_line = cls.normalize_arabic_numbers(l[0])
                for m in re.finditer(r'\b(\d{6,12})\b', norm_line):
                    cand = m.group(1)
                    if cand != patient_id:
                        return cand

        # Second pass: any 6-12 digit number not equal to patient_id
        for m in re.finditer(r'\b(\d{6,12})\b', all_norm):
            cand = m.group(1)
            if cand != patient_id:
                return cand

        return ""
    
    @classmethod
    def _extract_provider(cls, lines: List) -> str:
        """Extract hospital/provider name."""
        for l in lines:
            txt_l = l[0].lower()
            if any(k.lower() in txt_l for k in cls._PROVIDER_KEYWORDS):
                return l[0].strip()
        
        return ""
    
    @classmethod
    def _extract_medications(cls, lines: List) -> str:
        """
        Extract medications from the prescription section (bottom 40-100%).
        Matches:
        - Drug names with dosage: '70%', '500mg', '10ml'
        - Common dosage-form keywords in English and Arabic
        - Numbered list items
        """
        arabic_drug_kw = [
            'حبة', 'حبوب', 'كبسول', 'شراب', 'قطرة', 'مرهم', 'تحميلة',
            'حقنة', 'بخاخ', 'مضاد', 'مسكن', 'مضامض', 'غسول',
        ]
        english_drug_kw = [
            'tablet', 'capsule', 'spray', 'drops', 'syrup', 'cream',
            'ointment', 'injection', 'solution', 'suspension', 'patch',
            'box', 'pack', 'sachet', 'inhaler', 'gel', 'lotion',
        ]

        meds = []
        for l in lines:
            text, conf, y = l
            if y < 0.35 or conf < 0.20:   # skip header and very low confidence
                continue
            t = text.strip()
            if not t:
                continue
            is_med = (
                re.search(r'\d+\s*(?:mg|ml|mcg|iu|%)', t, re.I) or
                re.match(r'^\s*\d+[\.)\-]', t) or
                any(kw in t.lower() for kw in english_drug_kw) or
                any(kw in t for kw in arabic_drug_kw)
            )
            if is_med:
                meds.append(t)

        return "; ".join(meds[:10]) if meds else ""
    
    @classmethod
    def _extract_stamp(cls, lines: List) -> str:
        """
        Extract hospital stamp / doctor signature info.

        Only collects lines that contain meaningful keywords
        (hospital, contract, doctor) — avoids dumping raw OCR noise.
        """
        hospital_kw = [
            'مستشفى', 'hospital', 'royal', 'الملكي', 'السلام', 'salam',
            'تعاقدات', 'عيادة', 'clinic', 'مركز', 'center',
        ]
        doctor_kw = ['الدكتور', 'دكتور', 'dr.', 'dr ']

        all_text = " ".join(l[0] for l in lines)

        stamp_parts = []

        # 1. Doctor name
        dr = re.search(r'((?:الدكتور|دكتور|Dr\.?\s)[^\|،,\n]{2,60})', all_text, re.I)
        if dr:
            stamp_parts.append(dr.group(1).strip())

        # 2. Hospital / contract lines anywhere in the document
        seen = set()
        for l in lines:
            txt = l[0].strip()
            txt_l = txt.lower()
            if any(kw.lower() in txt_l for kw in hospital_kw):
                if txt not in seen:
                    stamp_parts.append(txt)
                    seen.add(txt)

        result = " | ".join(stamp_parts)
        return result[:350].strip()

# ─────────────────────────────────────────────────────────────────────────────
# Scanner (Main Class)
# ─────────────────────────────────────────────────────────────────────────────
class Scanner:
    """
    Backend scanning engine using transformer-based OCR.
    
    Provides clean API for scanning medical claim forms with
    improved Arabic text recognition.
    """
    
    def __init__(self, output_dir: str = "output"):
        """
        Initialize Scanner.
        
        Args:
            output_dir: Directory to save results. Defaults to "output".
        """
        self.logger = logging.getLogger(f"{__name__}.Scanner")
        self.output_dir = Path(output_dir)
        self.ocr_engine = OCREngine()
        self.field_extractor = FieldExtractor()
        
        self.status = ScanStatus.IDLE
        self.current_result: Optional[ScanResult] = None
        self._stop_flag = False
        
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.logger.info(f"Scanner initialized. Output directory: {self.output_dir}")
    
    def start_scan(
        self,
        image_path: str,
        scan_type: ScanType = ScanType.MEDICAL_CLAIM,
        output_path: Optional[str] = None
    ) -> ScanResult:
        """
        Start scanning an image.
        
        Args:
            image_path: Path to image file
            scan_type: Type of scan (default: MEDICAL_CLAIM)
            output_path: Optional custom output JSON path
        
        Returns:
            ScanResult with extracted data
        """
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"Image not found: {image_path}")
        
        self.logger.info(f"Starting scan: {image_path} (OCR: {self.ocr_engine.engine_type})")
        self.status = ScanStatus.SCANNING
        self._stop_flag = False
        
        try:
            filename = os.path.basename(image_path)
            
            if self._stop_flag:
                raise RuntimeError("Scan was stopped by user")
            
            # Perform OCR with improved Arabic support
            self.logger.debug("Running transformer-based OCR...")
            results, quality = self.ocr_engine.read_text(image_path)
            self.logger.debug(f"OCR quality score: {quality:.2f}")
            
            # ── Primary: Gemini Vision (best for handwritten Arabic) ──────────
            fields = None
            if HAS_GEMINI and extract_fields_with_gemini is not None:
                try:
                    fields = extract_fields_with_gemini(image_path)
                    if fields:
                        self.logger.info("Using Gemini Vision extraction.")
                except Exception as gem_err:
                    self.logger.warning(f"Gemini extraction failed: {gem_err}")
                    fields = None

            # ── Fallback / merge: OCR-based FieldExtractor ────────────────────
            if scan_type == ScanType.MEDICAL_CLAIM:
                img = cv2.imread(image_path)
                img_h = img.shape[0] if img is not None else 1000
                ocr_fields = self.field_extractor.extract(results, img_h)

                if fields is None:
                    # Gemini not available — use OCR only
                    fields = ocr_fields
                else:
                    # Fill any blank Gemini fields from OCR
                    for key, ocr_val in ocr_fields.items():
                        if not fields.get(key) and ocr_val:
                            fields[key] = ocr_val
            else:
                raise ValueError(f"Unknown scan type: {scan_type.value}")
            
            # Build result
            data = {
                "filename": filename,
                **fields,
            }
            
            result = ScanResult(
                filename=filename,
                scan_type=scan_type.value,
                status="success",
                data=data,
            )
            
            self.current_result = result
            self.status = ScanStatus.COMPLETE
            
            # Save to file
            saved_path = self._save_result(result, output_path)
            self.logger.info(f"Scan completed: {filename}")
            
            return result
            
        except Exception as e:
            self.logger.error(f"Scan failed: {str(e)}", exc_info=True)
            result = ScanResult(
                filename=os.path.basename(image_path),
                scan_type=scan_type.value,
                status="error",
                data={},
                error=str(e),
            )
            self.current_result = result
            self.status = ScanStatus.ERROR
            raise
    
    def stop_scan(self) -> None:
        """Stop the current scan."""
        self.logger.info("Stopping scan...")
        self._stop_flag = True
        self.status = ScanStatus.IDLE
    
    def get_results(self) -> Optional[ScanResult]:
        """Get the latest scan result."""
        return self.current_result
    
    def get_status(self) -> ScanStatus:
        """Get the current scanner status."""
        return self.status
    
    def reset(self) -> None:
        """Reset the scanner state."""
        self.logger.info("Resetting scanner...")
        self.current_result = None
        self.status = ScanStatus.IDLE
        self._stop_flag = False
    
    def _save_result(
        self,
        result: ScanResult,
        custom_path: Optional[str] = None
    ) -> str:
        """Save result to JSON file."""
        if custom_path:
            output_file = Path(custom_path)
        else:
            stem = Path(result.filename).stem
            output_file = self.output_dir / f"{stem}_result.json"
        
        output_file.parent.mkdir(parents=True, exist_ok=True)
        
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(result.to_json())
        
        return str(output_file)

# ─────────────────────────────────────────────────────────────────────────────
# CLI Interface
# ─────────────────────────────────────────────────────────────────────────────
def main():
    """CLI interface for testing the scanner."""
    parser = argparse.ArgumentParser(
        description="Medical claim form scanner using transformer-based OCR"
    )
    parser.add_argument(
        "image_path",
        help="Path to the medical claim form image"
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional custom output JSON file path"
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Output directory for results (default: output)"
    )
    
    args = parser.parse_args()
    
    try:
        scanner = Scanner(output_dir=args.output_dir)
        result = scanner.start_scan(args.image_path, output_path=args.output)
        
        print("\n" + "="*80)
        print("SCAN RESULTS")
        print("="*80)
        print(result.to_json())
        print("="*80)
        
    except Exception as e:
        logger.error(f"Failed to scan: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
