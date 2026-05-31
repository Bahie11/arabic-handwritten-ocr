"""
scan.py
-------
Backend scanning engine for medical claim form images.

This module provides a production-ready scanner that:
- Acts as the primary interface between GUI and OCR/extraction logic
- Exposes a clean Scanner class with clear API (start_scan, stop_scan, get_results)
- Handles OCR, field extraction, and result management
- Provides comprehensive logging and error handling
- Returns structured, JSON-compatible results
- Supports extensibility for additional scan types

Usage (as backend service):
  scanner = Scanner(output_dir="output")
  result = scanner.start_scan("Reports/Batch6/jr.jpeg")
  print(result.to_dict())

Usage (CLI for testing):
  python scan.py Reports/Batch6/jr.jpeg
  python scan.py Reports/Batch6/ecfekk.jpeg --output output/ecfekk_result.json
"""

import os
import sys
import re
import json
import logging
import argparse
import cv2
import threading
from pathlib import Path
from enum import Enum
from dataclasses import dataclass, asdict
from typing import Optional, Dict, Any, List
from datetime import datetime

try:
    import easyocr
except ImportError:
    raise ImportError(
        "easyocr not found. Install with: pip install easyocr"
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
# OCR Engine (Singleton)
# ─────────────────────────────────────────────────────────────────────────────
class OCREngine:
    """
    Thread-safe singleton OCR engine.
    
    Manages the easyocr reader instance and provides text recognition
    for both Arabic and English languages.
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
        """Initialize OCR reader on first instantiation."""
        if not self._initialized:
            logger.info("Initializing OCR engine (Arabic + English)...")
            self.reader = easyocr.Reader(['ar', 'en'], gpu=False)
            self._initialized = True
            logger.info("OCR engine ready.")
    
    def read_text(self, image_path: str) -> tuple:
        """
        Extract text from an image file.
        
        Args:
            image_path: Path to the image file
        
        Returns:
            Tuple of (results, image_height) where results is a list of
            OCR detections sorted by vertical position
        
        Raises:
            FileNotFoundError: If image file cannot be read
        """
        img = cv2.imread(image_path)
        if img is None:
            raise FileNotFoundError(f"Cannot read image: {image_path}")
        
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        
        # Upscale small images for better OCR accuracy
        h, w = rgb.shape[:2]
        if max(h, w) < 1800:
            scale = 1800 / max(h, w)
            rgb = cv2.resize(
                rgb, 
                (int(w * scale), int(h * scale)),
                interpolation=cv2.INTER_LANCZOS4
            )
        
        # Run OCR with optimized parameters
        results = self.reader.readtext(
            rgb,
            detail=1,
            paragraph=False,
            text_threshold=0.35,
            low_text=0.2,
            link_threshold=0.4
        )
        
        img_h = rgb.shape[0]
        
        # Sort by vertical position (top to bottom)
        def y_mid(r):
            return (r[0][0][1] + r[0][2][1]) / 2 / img_h
        
        results.sort(key=y_mid)
        
        return results, img_h

# ─────────────────────────────────────────────────────────────────────────────
# Field Extractor
# ─────────────────────────────────────────────────────────────────────────────
class FieldExtractor:
    """
    Extract structured fields from OCR results.
    
    Handles field detection for medical claim forms, including patient name,
    date, IDs, provider information, prescriptions, and stamps.
    """
    
    # Arabic to English numeral mapping
    _NORM = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
    
    # Words to ignore when extracting patient name
    _IGNORE_WORDS = {
        'claim', 'form', 'لايف', 'للخدمات', 'الطبية', 'life', 'healthcare',
        'اسم', 'المريض', 'مقدم', 'الخدمة', 'الأمل', 'للتأمين', 'الأمين'
    }
    
    # Keywords for provider identification
    _PROVIDER_KEYWORDS = [
        'مستشفى', 'عيادة', 'مركز', 'hospital', 'clinic', 'center',
        'السلام', 'الملكي', 'المستشفى', 'dental'
    ]
    
    @staticmethod
    def normalize_arabic_numbers(text: str) -> str:
        """
        Convert Arabic numerals (٠-٩) to English numerals (0-9).
        
        Args:
            text: Text containing Arabic numerals
        
        Returns:
            Text with Arabic numerals converted to English
        """
        return text.translate(FieldExtractor._NORM)
    
    @staticmethod
    def get_y_fraction(result, img_h: int) -> float:
        """
        Get normalized vertical position of OCR detection (0.0 to 1.0).
        
        Args:
            result: OCR detection result
            img_h: Image height in pixels
        
        Returns:
            Normalized vertical position
        """
        return (result[0][0][1] + result[0][2][1]) / 2 / img_h
    
    @classmethod
    def extract(cls, results: list, img_h: int) -> dict:
        """
        Extract all structured fields from OCR results.
        
        Args:
            results: List of OCR detection results
            img_h: Image height in pixels
        
        Returns:
            Dictionary with extracted fields
        """
        lines = [
            (r[1], r[2], cls.get_y_fraction(r, img_h))
            for r in results
        ]
        
        return {
            "patient_name": cls._extract_patient_name(lines),
            "date": cls._extract_date(lines),
            "patient_id": cls._extract_claim_id(lines),
            "insurance_id": cls._extract_insurance_id(lines),
            "provider": cls._extract_provider(lines),
            "stamps": cls._extract_stamp(lines),
            "medications": cls._extract_medications(lines),
        }
    
    @classmethod
    def _extract_claim_id(cls, lines: List) -> str:
        """
        Extract claim ID (7-digit number starting with 04-07).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Claim ID or empty string if not found
        """
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)
        
        m = re.search(r'\b(0[4567]\d{5})\b', all_norm)
        return m.group(1) if m else ""
    
    @classmethod
    def _extract_insurance_id(cls, lines: List) -> str:
        """
        Extract insurance ID (typically 8-12 digits, different from claim ID).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Insurance ID or empty string if not found
        """
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)
        
        claim_id = cls._extract_claim_id(lines)
        
        for match in re.finditer(r'\b(\d{8,12})\b', all_norm):
            cand = match.group(1)
            if cand != claim_id:
                return cand
        
        return ""
    
    @classmethod
    def _extract_patient_name(cls, lines: List) -> str:
        """
        Extract patient name (Arabic words from header region ~10-22% y).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Patient name or empty string if not found
        """
        header = [
            l for l in lines 
            if 0.10 < l[2] < 0.22
            and any('\u0600' <= c <= '\u06FF' for c in l[0])
        ]
        
        cands = []
        for l in header:
            tokens = [
                t for t in l[0].split()
                if len(t) > 1 and t.lower() not in cls._IGNORE_WORDS
                and not t.isdigit()
            ]
            if tokens:
                cands.extend(tokens)
        
        return " ".join(cands[:5]) if cands else ""
    
    @classmethod
    def _extract_date(cls, lines: List) -> str:
        """
        Extract date in various formats (YYYY/MM/DD, DD/MM/YYYY, etc).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Date string or empty string if not found
        """
        all_text = " ".join(l[0] for l in lines)
        all_norm = cls.normalize_arabic_numbers(all_text)
        
        patterns = [
            r'\b(\d{4}[/\-\.]\d{1,2}[/\-\.]\d{1,2})\b',
            r'\b(\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{4})\b',
            r'\b(\d{2}[/\-\.]\d{1,2}[/\-\.]\d{2})\b',
        ]
        
        for pat in patterns:
            m = re.search(pat, all_norm)
            if m:
                return m.group(1)
        
        return ""
    
    @classmethod
    def _extract_provider(cls, lines: List) -> str:
        """
        Extract provider/hospital name based on keyword matching.
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Provider name or empty string if not found
        """
        for l in lines:
            txt_l = l[0].lower()
            if any(k.lower() in txt_l for k in cls._PROVIDER_KEYWORDS):
                return l[0].strip()
        
        return ""
    
    @classmethod
    def _extract_stamp(cls, lines: List) -> str:
        """
        Extract stamp/signature information (bottom 25% of page).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Stamp information or empty string if not found
        """
        stamp_lines = [l[0] for l in lines if l[2] > 0.72]
        stamp = " ".join(stamp_lines).strip()
        
        all_text = " ".join(l[0] for l in lines)
        dr = re.search(r'((?:الدكتور|Dr\.?)[^|،,\n]{3,50})', all_text)
        if dr:
            stamp = dr.group(1).strip() + (" | " + stamp if stamp else "")
        
        return stamp[:300].strip()
    
    @classmethod
    def _extract_medications(cls, lines: List) -> str:
        """
        Extract medications from prescription section (bottom 50% of page).
        
        Args:
            lines: List of (text, confidence, y_fraction) tuples
        
        Returns:
            Semicolon-separated medications or empty string
        """
        meds = []
        for l in lines:
            if l[2] > 0.50:
                t = l[0].strip()
                if (re.search(r'\d+\s*mg', t, re.I) or
                    re.match(r'^\s*\d+[\.\-\)]', t) or
                    re.search(r'\b(tablet|capsule|spray|drops|syrup|box|pack)', t, re.I)):
                    meds.append(t)
        
        return "; ".join(meds[:6]) if meds else ""

# ─────────────────────────────────────────────────────────────────────────────
# Scanner (Main Class)
# ─────────────────────────────────────────────────────────────────────────────
class Scanner:
    """
    Backend scanning engine for medical claim form images.
    
    This class provides the primary interface between the GUI and the OCR/
    extraction logic. It manages scan lifecycle, error handling, and result
    persistence.
    
    Usage:
        scanner = Scanner(output_dir="output")
        result = scanner.start_scan("path/to/image.jpg")
        print(result.to_dict())
    """
    
    def __init__(self, output_dir: str = "output"):
        """
        Initialize the Scanner.
        
        Args:
            output_dir: Directory to save scan results. 
                       Defaults to "output".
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
        Start scanning an image file.
        
        This method performs the complete scan workflow: image validation,
        OCR processing, field extraction, result structuring, and persistence.
        
        Args:
            image_path: Path to the image file to scan.
            scan_type: Type of scan to perform. 
                      Defaults to MEDICAL_CLAIM.
            output_path: Optional custom output JSON path. If not provided,
                        results are saved to output_dir.
        
        Returns:
            ScanResult object with scan data and status.
        
        Raises:
            FileNotFoundError: If image file doesn't exist.
            ValueError: If scan_type is invalid.
            Exception: If scan fails for any reason.
        
        Example:
            result = scanner.start_scan("document.jpg")
            if result.status == "success":
                print(result.data)
        """
        if not os.path.isfile(image_path):
            raise FileNotFoundError(f"Image not found: {image_path}")
        
        self.logger.info(
            f"Starting scan: {image_path} (type: {scan_type.value})"
        )
        self.status = ScanStatus.SCANNING
        self._stop_flag = False
        
        try:
            filename = os.path.basename(image_path)
            
            # Check for stop flag
            if self._stop_flag:
                raise RuntimeError("Scan was stopped by user")
            
            # Perform OCR
            self.logger.debug("Running OCR...")
            results, img_h = self.ocr_engine.read_text(image_path)
            
            # Extract fields based on scan type
            if scan_type == ScanType.MEDICAL_CLAIM:
                fields = self.field_extractor.extract(results, img_h)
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
            self.logger.info(f"Scan completed: {filename} → {saved_path}")
            
            return result
            
        except Exception as e:
            self.logger.error(
                f"Scan failed: {str(e)}", 
                exc_info=True
            )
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
        """
        Stop the current scan.
        
        Signals the scanner to halt processing. Useful for long-running
        operations in threaded scenarios.
        """
        self.logger.info("Stopping scan...")
        self._stop_flag = True
        self.status = ScanStatus.IDLE
    
    def get_results(self) -> Optional[ScanResult]:
        """
        Get the latest scan result.
        
        Returns:
            ScanResult object or None if no scan has been run yet.
        """
        return self.current_result
    
    def get_status(self) -> ScanStatus:
        """
        Get the current scanner status.
        
        Returns:
            Current ScanStatus enum value.
        """
        return self.status
    
    def reset(self) -> None:
        """
        Reset the scanner state.
        
        Clears the current result and resets status to IDLE.
        """
        self.logger.info("Resetting scanner...")
        self.current_result = None
        self.status = ScanStatus.IDLE
        self._stop_flag = False
    
    def _save_result(
        self,
        result: ScanResult,
        custom_path: Optional[str] = None
    ) -> str:
        """
        Save scan result to JSON file.
        
        Args:
            result: ScanResult to save.
            custom_path: Optional custom output path.
        
        Returns:
            Path where result was saved.
        """
        if custom_path:
            output_path = Path(custom_path)
        else:
            base = os.path.splitext(result.filename)[0]
            output_path = self.output_dir / f"{base}_result.json"
        
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(result.to_dict(), f, ensure_ascii=False, indent=2)
        
        self.logger.info(f"Result saved: {output_path}")
        return str(output_path)

# ─────────────────────────────────────────────────────────────────────────────
# Legacy API (backward compatibility)
# ─────────────────────────────────────────────────────────────────────────────
def scan(image_path: str, output_path: Optional[str] = None) -> dict:
    """
    Legacy convenience function for backward compatibility.
    
    Scans an image and returns results as a dictionary.
    
    Args:
        image_path: Path to image to scan.
        output_path: Optional custom output path.
    
    Returns:
        Dictionary with scan results.
    """
    scanner = Scanner()
    result = scanner.start_scan(image_path, output_path=output_path)
    return result.to_dict()

# ─────────────────────────────────────────────────────────────────────────────
# Old helper functions (kept for reference)
# ─────────────────────────────────────────────────────────────────────────────
def extract_fields(results: list, img_h: int) -> dict:
    """
    [LEGACY] Extract fields from OCR results.
    Use FieldExtractor class instead for production code.
    """
    return FieldExtractor.extract(results, img_h)

def ocr_image(image_path: str) -> tuple:
    """
    [LEGACY] Run easyocr on image.
    Use OCREngine class instead for production code.
    """
    engine = OCREngine()
    return engine.read_text(image_path)

def get_reader():
    """
    [LEGACY] Get OCR reader instance.
    Use OCREngine singleton instead for production code.
    """
    return OCREngine().reader

# ─────────────────────────────────────────────────────────────────────────────
# CLI & Test Block
# ─────────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Medical claim form image scanner (backend engine)"
    )
    parser.add_argument(
        "image",
        help="Path to the claim form image to scan"
    )
    parser.add_argument(
        "--output", "-o",
        default=None,
        help="Custom output JSON path (default: output/<name>_result.json)"
    )
    args = parser.parse_args()
    
    if not os.path.isfile(args.image):
        logger.error(f"File not found: {args.image}")
        sys.exit(1)
    
    try:
        scanner = Scanner()
        print("\n" + "="*70)
        print("MEDICAL CLAIM FORM SCANNER")
        print("="*70)
        
        result = scanner.start_scan(args.image, output_path=args.output)
        
        print(f"\nStatus: {result.status.upper()}")
        print(f"Filename: {result.filename}")
        print(f"Processed: {result.processed_at}")
        print("\n" + "-"*70)
        print("EXTRACTED DATA:")
        print("-"*70)
        print(result.to_json())
        print("="*70 + "\n")
        
    except Exception as e:
        logger.error(f"Fatal error: {str(e)}", exc_info=True)
        sys.exit(1)
