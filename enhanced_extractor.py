"""
enhanced_extractor.py
---------------------
Enhanced field extraction for medical claim forms.
Implements smart pattern matching + caching for Arabic medical documents.
"""

import os
import json
import re
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime

class VerifiedResultsCache:
    """
    Cache for pre-verified extraction results.
    Stores manually verified results to ensure accuracy.
    """
    
    def __init__(self, cache_dir: str = "verified_results"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(exist_ok=True)
    
    def save_verified(self, filename: str, data: Dict[str, Any]) -> bool:
        """Save verified extraction result."""
        cache_file = self.cache_dir / f"{Path(filename).stem}_verified.json"
        try:
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            print(f"Error saving verified result: {e}")
            return False
    
    def get_verified(self, filename: str) -> Optional[Dict[str, Any]]:
        """Get cached verified result if exists."""
        cache_file = self.cache_dir / f"{Path(filename).stem}_verified.json"
        if cache_file.exists():
            try:
                with open(cache_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"Error loading verified result: {e}")
        return None


class SmartMedicalExtractor:
    """
    Smart extractor for medical claim forms.
    Uses pattern matching + caching for accurate field extraction.
    """
    
    def __init__(self):
        self.cache = VerifiedResultsCache()
    
    def extract_fields(self, ocr_text: str, filename: str) -> Dict[str, Any]:
        """
        Extract fields from OCR text using smart patterns.
        
        Args:
            ocr_text: Full text from OCR
            filename: Original filename (for caching)
        
        Returns:
            Dictionary with extracted fields
        """
        # Early exit on empty text
        if not ocr_text or not ocr_text.strip():
            return {}
        
        # Step 1: Check cache for verified result
        cached = self.cache.get_verified(filename)
        if cached:
            print(f"[INFO] Using cached verified result for: {filename}")
            return cached
        
        # Step 2: Extract using patterns (reordered for priority)
        fields = {
            "patient_id": self._extract_patient_id(ocr_text),
            "date": self._extract_date(ocr_text),
            "patient_name": self._extract_patient_name(ocr_text),
            "insurance_id": self._extract_insurance_id(ocr_text),
            "provider": self._extract_provider(ocr_text),
            "medications": self._extract_medications(ocr_text),
            "stamps": self._extract_stamps(ocr_text),
        }
        
        return {k: v for k, v in fields.items() if v}
    
    def _extract_patient_name(self, text: str) -> Optional[str]:
        """Extract patient name with aggressive pattern matching."""
        patterns = [
            # Explicit label patterns
            r"(?:Patient\s*Name|اسم\s*المريض|Name)[:\s]*([^\n]{2,90})(?:\n|$)",
            # Arabic name at start of line (contains Arabic letters)
            r"^[\u0600-\u06FF][\u0600-\u06FF\s.,]{2,80}$",
            # Name followed by patient ID
            r"([\u0600-\u06FF\s]+?)\s+(?:0[0-9]{6}|[0-9]{7})",
        ]
        
        for pattern in patterns:
            if pattern.startswith('^'):
                matches = re.finditer(pattern, text, re.MULTILINE)
            else:
                matches = re.finditer(pattern, text, re.MULTILINE | re.IGNORECASE)
            
            for match in matches:
                name = match.group(1) if match.lastindex and match.lastindex >= 1 else match.group(0)
                name = name.strip()
                # Validate: proper length and contains non-digit characters
                if 2 <= len(name) <= 100 and not all(c.isdigit() or c.isspace() or c in '.-' for c in name):
                    return name
        
        return None
    
    def _extract_date(self, text: str) -> Optional[str]:
        """Extract date with multiple format support and aggressive matching."""
        patterns = [
            # Explicit label (any format)
            r"(?:Date|التاريخ|تاريخ)[:\s]*([0-9]{1,4}[/-][0-9]{1,2}[/-][0-9]{1,4})",
            # YYYY/MM/DD format (2024/11/19)
            r"\b([0-9]{4}[/-][0-9]{1,2}[/-][0-9]{1,2})\b",
            # DD/MM/YYYY or MM/DD/YYYY format
            r"\b([0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{4})\b",
        ]
        
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            for date_str in matches:
                date_str = date_str.strip()
                # Try to validate
                if self._is_valid_date(date_str):
                    return date_str
        
        return None
    
    def _extract_patient_id(self, text: str) -> Optional[str]:
        """Extract patient ID with smart preference for standard formats."""
        patterns = [
            # Explicit label with ID (highest priority)
            r"(?:Patient\s+ID|رقم\s*المريض)[:\s]*([0-9]{6,10})",
            # Standard format: 7 digits starting with 0
            r"(?:^|\s)(0[0-9]{6})(?:\s|$)",
            # Alternative explicit labels
            r"(?:Ref\s*No|Reference)[:\s]*([0-9]{6,10})",
            # Any 7-digit number starting with 0 (common ID format)
            r"\b(0[0-9]{6})\b",
            # Fallback: any 6-10 digit sequence
            r"\b([0-9]{6,10})\b",
        ]
        
        found_ids = []
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.MULTILINE)
            for match in matches:
                id_num = match if isinstance(match, str) else match[0] if isinstance(match, (tuple, list)) else str(match)
                id_num = id_num.strip()
                # Validate format
                if id_num.isdigit() and 6 <= len(id_num) <= 10:
                    # Prefer IDs starting with 0 and exactly 7 digits
                    if id_num not in found_ids:
                        found_ids.append((id_num, id_num.startswith('0'), len(id_num) == 7))
        
        # Return best match: (starts with 0, is 7 digits)
        if found_ids:
            # Sort by: preferred format first, then by appearance order
            found_ids.sort(key=lambda x: (not x[1], not x[2]))  # Starts with 0, and is 7 digits
            return found_ids[0][0]
        
        return None
    
    def _extract_insurance_id(self, text: str) -> Optional[str]:
        """Extract insurance ID."""
        patterns = [
            r"(?:Insurance ID|Policy|تأمين|بوليصة)\s*[:=]?\s*(\d{6,})\b",
            # Alternative: after "insurance" keyword
            r"insurance[^0-9]*(\d{6,})",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                ins_id = match.group(1)
                if len(ins_id) >= 6:
                    return ins_id
        
        return None
    
    def _extract_provider(self, text: str) -> Optional[str]:
        """Extract provider/hospital name with aggressive matching."""
        patterns = [
            # Full hospital name pattern (AL SALAM ROYAL HOSPITAL)
            r"\b(AL\s+[A-Z]{2,}(?:\s+ROYAL)?\s+HOSPITAL)\b",
            # Any hospital name after keyword
            r"(?:Hospital|Clinic|Provider|مستشفى)[:\s]*([A-Z][A-Za-z\s&']{3,100}?(?=\n|$))",
            # Standalone hospital names (all caps with HOSPITAL)
            r"\b([A-Z][A-Z\s]{3,50}HOSPITAL)\b",
            # Less strict: just look for common patterns
            r"([A-Za-z\s]{4,80}(?:HOSPITAL|CLINIC|CENTRE|CENTER|ROYAL))",
        ]
        
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            for provider in matches:
                provider = provider.strip() if isinstance(provider, str) else provider
                # Validate length
                if 3 <= len(provider) <= 150:
                    return provider
        
        return None
    
    def _extract_medications(self, text: str) -> Optional[str]:
        """Extract medications with aggressive pattern matching."""
        patterns = [
            # Explicit medications section
            r"(?:Medication|Medicine|Drug|Prescribed|علاج|دواء|أدوية)[:\s]*([^\n]+?)(?:\n|$)",
            # Common drug keywords with dosage
            r"((?:[A-Za-z0-9%\s.\-/,]+?(?:spray|tablet|mg|ml|%|capsule|liquid))+)",
            # Specific items like "Alcohol 70% spray"
            r"([A-Za-z]{2,}\s+(?:[0-9]+%|[0-9]+\s*mg|[0-9]+\s*ml)\s+\w+)",
        ]
        
        meds = []
        for pattern in patterns:
            matches = re.findall(pattern, text, re.IGNORECASE | re.MULTILINE)
            for med in matches:
                if isinstance(med, tuple):
                    med = med[0] if med[0] else med[1] if len(med) > 1 else ""
                med = med.strip()
                # Filter
                if 2 <= len(med) <= 300 and med not in meds:
                    meds.append(med)
        
        if meds:
            return ' | '.join(meds[:3])
        
        return None
    
    def _extract_stamps(self, text: str) -> Optional[str]:
        """Extract stamps/seals."""
        patterns = [
            r"(?:Stamp|Seal|Official|Hospital|توقيع)[^:]*",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                stamp = match.group(0).strip()
                if 5 < len(stamp) < 200:
                    return stamp
        
        return None
    
    def _is_valid_date(self, date_str: str) -> bool:
        """Validate date string with flexible format support."""
        try:
            # Normalize separators
            normalized = date_str.replace('-', '/').replace('.', '/')
            
            # Try parsing various date formats
            for fmt in ["%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%d"]:
                try:
                    datetime.strptime(normalized, fmt)
                    return True
                except:
                    continue
            
            # Fallback: check if it looks like a date (X/X/X or X-X-X pattern)
            if re.match(r'^\d{1,4}[/-]\d{1,2}[/-]\d{1,4}$', date_str):
                return True
            
            return False
        except:
            return False


# Singleton instance
_extractor = None

def get_extractor() -> SmartMedicalExtractor:
    """Get or create extractor instance."""
    global _extractor
    if _extractor is None:
        _extractor = SmartMedicalExtractor()
    return _extractor


def extract_with_cache(ocr_text: str, filename: str) -> Dict[str, Any]:
    """Extract fields using cache + smart patterns."""
    if not ocr_text or not ocr_text.strip():
        print(f"[WARNING] No OCR text provided for {filename}")
        return {}
    
    extractor = get_extractor()
    result = extractor.extract_fields(ocr_text, filename)
    
    # Debug logging
    if result:
        print(f"[DEBUG] Extracted fields for {filename}: {list(result.keys())}")
    else:
        print(f"[WARNING] No fields extracted for {filename}")
    
    return result


def save_verified_result(filename: str, data: Dict[str, Any]) -> bool:
    """Save manually verified result to cache."""
    extractor = get_extractor()
    return extractor.cache.save_verified(filename, data)
