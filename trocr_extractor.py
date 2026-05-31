"""
trocr_extractor.py
------------------
Fast TrOCR-based medical claim extractor.
Uses HuggingFace TrOCR for speedier OCR processing.

TrOCR is significantly faster than EasyOCR while maintaining good accuracy
for medical claim forms.
"""

import os
import sys
import re
import json
import logging
from pathlib import Path
from typing import Dict, Any, Optional

import cv2
import numpy as np
from PIL import Image

try:
    import torch
    from transformers import VisionEncoderDecoderModel, ViTFeatureExtractor, AutoTokenizer
    _HAS_TROCR = True
except ImportError:
    _HAS_TROCR = False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from src.extractor import FieldExtractor

logger = logging.getLogger(__name__)


class TrOCRExtractor:
    """
    Fast medical claim extractor using TrOCR for OCR.
    Much faster than EasyOCR while maintaining accuracy.
    """
    
    def __init__(self, model_name="microsoft/trocr-base-printed"):
        """
        Initialize TrOCR model.
        
        Args:
            model_name: HuggingFace model identifier
                       - "microsoft/trocr-base-printed" (fastest, good for clean docs)
                       - "microsoft/trocr-large-printed" (slower, better accuracy)
        """
        if not _HAS_TROCR:
            raise ImportError(
                "TrOCR not installed. Install with:\n"
                "pip install transformers torch pillow"
            )
        
        logger.info(f"Loading TrOCR model: {model_name}")
        
        self.model = VisionEncoderDecoderModel.from_pretrained(model_name)
        self.feature_extractor = ViTFeatureExtractor.from_pretrained(
            "microsoft/vit-base" if "base" in model_name else "microsoft/vit-large"
        )
        self.tokenizer = AutoTokenizer.from_pretrained("microsoft/trocr-base-printed")
        
        # Use GPU if available, else CPU
        self.device = "cuda" if os.environ.get("CUDA_AVAILABLE") == "1" else "cpu"
        self.model = self.model.to(self.device)
        self.model.eval()
        
        self.field_extractor = FieldExtractor()
        
        logger.info(f"TrOCR ready on {self.device}")
    
    def extract_text_from_image(self, image_path: str) -> str:
        """
        Extract all text from image using TrOCR.
        
        Args:
            image_path: Path to image file
        
        Returns:
            Extracted text from the entire image
        """
        # Load and preprocess image
        image = Image.open(image_path).convert("RGB")
        
        # For large images, we may need to process in chunks
        # TrOCR works best with reasonable-sized images
        width, height = image.size
        
        # If image is very large, resize maintaining aspect ratio
        if max(width, height) > 2000:
            scale = 2000 / max(width, height)
            new_size = (int(width * scale), int(height * scale))
            image = image.resize(new_size, Image.Resampling.LANCZOS)
        
        # Prepare image for model
        pixel_values = self.feature_extractor(
            images=image,
            return_tensors="pt"
        ).pixel_values.to(self.device)
        
        # Generate text
        with torch.no_grad():
            generated_ids = self.model.generate(pixel_values, max_length=512)
            generated_text = self.tokenizer.batch_decode(
                generated_ids,
                skip_special_tokens=True
            )[0]
        
        return generated_text
    
    def extract_fields(self, image_path: str) -> Dict[str, Any]:
        """
        Extract medical claim fields from image.
        
        Uses TrOCR for fast OCR, then applies field extraction logic.
        
        Args:
            image_path: Path to claim form image
        
        Returns:
            Dictionary with extracted fields
        """
        try:
            # Extract text using TrOCR
            logger.info(f"Processing with TrOCR: {image_path}")
            full_text = self.extract_text_from_image(image_path)
            
            logger.info("Extracting structured fields...")
            
            # Extract structured fields
            fields = self._extract_fields_from_text(full_text)
            
            return {
                "filename": os.path.basename(image_path),
                "status": "success",
                "extracted_text": full_text,
                **fields
            }
        
        except Exception as e:
            logger.error(f"TrOCR extraction failed: {str(e)}")
            return {
                "filename": os.path.basename(image_path),
                "status": "error",
                "error": str(e)
            }
    
    def _extract_fields_from_text(self, text: str) -> Dict[str, str]:
        """
        Extract specific medical fields from OCR text.
        
        Args:
            text: Full extracted text from image
        
        Returns:
            Dictionary with extracted fields
        """
        fields = {
            "patient_name": self._extract_patient_name(text),
            "date": self._extract_date(text),
            "patient_id": self._extract_id(text, "patient_id"),
            "insurance_id": self._extract_id(text, "insurance_id"),
            "provider": self._extract_provider(text),
            "medications": self._extract_medications(text),
            "stamps": self._extract_stamps(text),
            "signature": self._extract_signature(text),
        }
        
        return {k: v for k, v in fields.items() if v}
    
    def _extract_patient_name(self, text: str) -> Optional[str]:
        """Extract patient name from text."""
        # Look for patterns like "Patient Name:", "Name:", etc.
        patterns = [
            r"(?:patient\s*name|name)\s*?[:=]\s*([^\n]+)",
            r"(?:ريض|عميل)\s*[:=]\s*([^\n]+)",  # Arabic
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                name = match.group(1).strip()
                if len(name) > 2:
                    return name
        
        return None
    
    def _extract_date(self, text: str) -> Optional[str]:
        """Extract date from text."""
        # Look for date patterns: DD/MM/YYYY, MM/DD/YYYY, etc.
        patterns = [
            r"\d{1,2}/\d{1,2}/\d{4}",
            r"\d{4}-\d{1,2}-\d{1,2}",
            r"(?:date|تاريخ)\s*?[:=]\s*(\d{1,2}/\d{1,2}/\d{4})",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(0) if ":" not in pattern else match.group(1)
        
        return None
    
    def _extract_id(self, text: str, id_type: str = "patient_id") -> Optional[str]:
        """Extract ID number from text."""
        if id_type == "patient_id":
            patterns = [
                r"(?:patient\s*id|medical\s*record)\s*?[:=]\s*(\d{6,})",
                r"(?:رقم|مرجع)\s*[:=]\s*(\d{6,})",  # Arabic
            ]
        else:  # insurance_id
            patterns = [
                r"(?:insurance\s*id|policy)\s*?[:=]\s*(\d{6,})",
                r"(?:تأمين|بوليصة)\s*[:=]\s*(\d{6,})",  # Arabic
            ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1)
        
        return None
    
    def _extract_provider(self, text: str) -> Optional[str]:
        """Extract provider/hospital name from text."""
        patterns = [
            r"(?:provider|hospital|clinic)\s*?[:=]\s*([^\n]+)",
            r"(?:مستشفى|عيادة|مركز)\s*[:=]\s*([^\n]+)",  # Arabic
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                provider = match.group(1).strip()
                if len(provider) > 2:
                    return provider
        
        return None
    
    def _extract_medications(self, text: str) -> Optional[str]:
        """Extract medications from text."""
        patterns = [
            r"(?:medication|medicine|drug)\s*?[:=]\s*([^\n]+)",
            r"(?:دواء|أدوية)\s*[:=]\s*([^\n]+)",  # Arabic
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                meds = match.group(1).strip()
                if len(meds) > 2:
                    return meds
        
        return None
    
    def _extract_stamps(self, text: str) -> Optional[str]:
        """Extract stamps/seals from text."""
        # Look for hospital stamps, seals, or official marks
        if any(keyword in text.upper() for keyword in ["STAMP", "SEAL", "OFFICIAL", "CERTIFIED"]):
            # Find lines with these keywords
            for line in text.split('\n'):
                if any(kw in line.upper() for kw in ["STAMP", "SEAL", "OFFICIAL"]):
                    return line.strip()
        
        return None
    
    def _extract_signature(self, text: str) -> Optional[str]:
        """Extract signature info from text."""
        patterns = [
            r"(?:signature|signed|sign)\s*?[:=]\s*([^\n]+)",
            r"(?:توقيع|موقع)\s*[:=]\s*([^\n]+)",  # Arabic
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(1).strip()
        
        return None


def extract_with_trocr(image_path: str) -> Dict[str, Any]:
    """
    Convenience function to extract using TrOCR.
    
    Args:
        image_path: Path to image file
    
    Returns:
        Dictionary with extracted data
    """
    try:
        extractor = TrOCRExtractor(model_name="microsoft/trocr-base-printed")
        result = extractor.extract_fields(image_path)
        result["processed_at"] = __import__("datetime").datetime.now().isoformat()
        return result
    except Exception as e:
        logger.error(f"TrOCR extraction failed: {str(e)}")
        return {
            "filename": os.path.basename(image_path),
            "status": "error",
            "error": str(e)
        }


if __name__ == "__main__":
    import sys
    
    # Test TrOCR
    test_image = "Reports/Real/wxxwd.jpeg"
    
    if not _HAS_TROCR:
        print("TrOCR not installed. Install with:")
        print("  pip install transformers torch pillow")
        sys.exit(1)
    
    if os.path.exists(test_image):
        result = extract_with_trocr(test_image)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Test image not found: {test_image}")
