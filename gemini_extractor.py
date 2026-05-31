"""
gemini_extractor.py
-------------------
Uses Google Gemini Vision to extract structured fields from medical claim
form images.  Handles handwritten Arabic text far better than OCR engines.

Usage:
    from gemini_extractor import extract_fields_with_gemini
    fields = extract_fields_with_gemini("path/to/image.png")
    # Returns dict: patient_name, date, patient_id, insurance_id,
    #               provider, medications, stamps

Set the GEMINI_API_KEY environment variable (or pass api_key= argument).
"""

import os
import re
import json
import logging
import base64
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── Auto-load .env from the project root ─────────────────────────────────────
def _load_dotenv():
    """Load KEY=VALUE pairs from .env into os.environ (no external library needed)."""
    env_path = Path(__file__).parent / ".env"
    if not env_path.is_file():
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)

_load_dotenv()

# ── Try to import the Gemini SDK ─────────────────────────────────────────────
try:
    import google.generativeai as genai
    HAS_GEMINI = True
except ImportError:
    HAS_GEMINI = False
    logger.warning("google-generativeai not installed. Run: pip install google-generativeai")


# ── Prompt sent to Gemini ─────────────────────────────────────────────────────
_PROMPT = """
This is an Arabic medical insurance claim form image.
Please read ALL handwritten and printed text carefully and extract the following fields.
Return your answer ONLY as a valid JSON object — no markdown, no explanation, just the JSON.

Fields to extract:
- patient_name   : Full name of the patient (اسم المريض), usually handwritten in Arabic at the top
- date           : Date on the form (تاريخ), in DD/MM/YYYY format
- patient_id     : Patient ID number (usually 7 digits starting with 0)
- insurance_id   : Insurance/membership ID number (different from patient_id)
- provider       : Hospital or clinic name (مقدم الخدمة / اسم المستشفى)
- medications    : Any medications written in the prescriptions section (الدواء)
- stamps         : Any visible hospital stamps, seals, or doctor signatures

If a field is not visible or not readable, use an empty string "".
Return ONLY this JSON structure:
{
  "patient_name": "",
  "date": "",
  "patient_id": "",
  "insurance_id": "",
  "provider": "",
  "medications": "",
  "stamps": ""
}
"""


def extract_fields_with_gemini(
    image_path: str,
    api_key: Optional[str] = None,
    model_name: str = "gemini-1.5-flash",
) -> Optional[dict]:
    """
    Send the image to Gemini Vision and return extracted fields as a dict.

    Returns None if Gemini is unavailable, the API key is missing, or any
    error occurs — callers should fall back to OCR in that case.
    """
    if not HAS_GEMINI:
        logger.debug("Gemini SDK not available — skipping.")
        return None

    key = api_key or os.environ.get("GEMINI_API_KEY", "")
    if not key:
        logger.debug("GEMINI_API_KEY not set — skipping Gemini extraction.")
        return None

    if not Path(image_path).is_file():
        logger.warning(f"Image not found: {image_path}")
        return None

    try:
        genai.configure(api_key=key)
        model = genai.GenerativeModel(model_name)

        # Read image and encode
        with open(image_path, "rb") as f:
            img_bytes = f.read()

        # Determine MIME type
        suffix = Path(image_path).suffix.lower()
        mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".png": "image/png", ".bmp": "image/bmp",
                    ".webp": "image/webp", ".tiff": "image/tiff"}
        mime = mime_map.get(suffix, "image/jpeg")

        image_part = {"mime_type": mime, "data": img_bytes}

        logger.info(f"Sending image to Gemini Vision ({model_name})...")
        response = model.generate_content([_PROMPT, image_part])
        raw_text = response.text.strip()

        # Strip markdown code fences if present
        raw_text = re.sub(r'^```(?:json)?\s*', '', raw_text, flags=re.M)
        raw_text = re.sub(r'\s*```$', '', raw_text, flags=re.M)
        raw_text = raw_text.strip()

        fields = json.loads(raw_text)

        # Normalise to ensure all expected keys exist
        expected = ["patient_name", "date", "patient_id",
                    "insurance_id", "provider", "medications", "stamps"]
        result = {k: str(fields.get(k, "")).strip() for k in expected}

        logger.info(
            f"Gemini extraction succeeded. "
            f"patient_name={result['patient_name']!r}, "
            f"date={result['date']!r}"
        )
        return result

    except json.JSONDecodeError as e:
        logger.warning(f"Gemini returned non-JSON response: {e} — raw: {raw_text[:200]}")
        return None
    except Exception as e:
        logger.warning(f"Gemini extraction failed: {e}")
        return None
