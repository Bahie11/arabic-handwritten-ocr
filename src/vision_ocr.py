"""
vision_ocr.py
-------------
Google Cloud Vision API OCR integration.

Replaces/supplements easyocr for superior multilingual (Arabic + English)
OCR on medical claim form images, including handwritten Arabic text.

Setup (one-time):
  1. Create a Google Cloud project at https://console.cloud.google.com
  2. Enable the "Cloud Vision API"
  3. Create a Service Account → download the JSON key file
  4. Set the environment variable:
       $env:GOOGLE_APPLICATION_CREDENTIALS = "C:\\path\\to\\key.json"
  OR pass the key path directly:
       VisionOCR(credentials_path="C:/path/to/key.json")

Usage:
  from src.vision_ocr import VisionOCR
  ocr = VisionOCR()
  text, confidence = ocr.read_crop(crop_rgb_numpy_array)
"""

import os
import io
import re
import numpy as np  # type: ignore
import cv2  # type: ignore
from typing import Optional, Tuple, Any, Dict, List, cast

# Project root (parent of src/)
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Optional override set by set_vision_credentials() or model.py --credentials
_FORCED_CREDENTIALS_PATH: Optional[str] = None

_DEFAULT_KEY_FILENAMES = (
    "credentials.json",
    "google-vision-credentials.json",
    "gcp-service-account.json",
    "service-account.json",
    "vision-key.json",
)

# ── Try importing Google Vision ──────────────────────────────────────────────
try:
    from google.cloud import vision  # type: ignore
    from google.oauth2 import service_account  # type: ignore
    VISION_AVAILABLE = True
except ImportError:
    VISION_AVAILABLE = False
    print("[vision_ocr] google-cloud-vision not installed. "
          "Run: pip install google-cloud-vision")


class VisionOCR:
    """
    Google Cloud Vision Document Text Detection wrapper.
    Supports Arabic, English, and mixed text out-of-the-box.
    """

    def __init__(self, credentials_path: Optional[str] = None):
        """
        Args:
            credentials_path: Optional path to service account JSON key file.
                              If None, uses GOOGLE_APPLICATION_CREDENTIALS env var.
        """
        if not VISION_AVAILABLE:
            raise RuntimeError(
                "google-cloud-vision is not installed.\n"
                "Run: pip install google-cloud-vision"
            )

        if credentials_path:
            creds = service_account.Credentials.from_service_account_file(
                credentials_path
            )
            self.client = vision.ImageAnnotatorClient(credentials=creds)
        else:
            # Uses GOOGLE_APPLICATION_CREDENTIALS env var automatically
            self.client = vision.ImageAnnotatorClient()

        print("[vision_ocr] Google Vision API client initialised.")

    # ── Core OCR ──────────────────────────────────────────────────────────────
    def _ndarray_to_bytes(self, crop_rgb: np.ndarray) -> bytes:
        """Convert RGB numpy array to JPEG bytes for the Vision API."""
        bgr = cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2BGR)
        success, buf = cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not success:
            raise ValueError("Failed to encode image crop to JPEG")
        return buf.tobytes()

    def read_crop(self, crop_rgb: np.ndarray) -> Tuple[str, float]:
        """
        Run Google Vision OCR on an RGB crop.
        Returns (text, confidence) where confidence is 0-1.
        Uses DOCUMENT_TEXT_DETECTION for best accuracy on dense text.
        """
        if crop_rgb is None or crop_rgb.size == 0:
            return "", 0.0

        img_bytes = self._ndarray_to_bytes(crop_rgb)
        image = vision.Image(content=img_bytes)

        try:
            response = self.client.document_text_detection(image=image)
        except Exception as e:
            print(f"  [vision_ocr][ERROR] API call failed: {e}")
            return "", 0.0

        if response.error.message:
            print(f"  [vision_ocr][ERROR] {response.error.message}")
            return "", 0.0

        full_text = response.full_text_annotation
        if not full_text or not full_text.text:
            return "", 0.0

        # Compute average confidence across all symbols
        confidences = []
        for page in full_text.pages:
            for block in page.blocks:
                for para in block.paragraphs:
                    for word in para.words:
                            for sym in word.symbols:
                                conf = getattr(sym, 'confidence', 0.0)
                                if conf > 0:
                                    confidences.append(float(conf))

        avg_conf = float(np.mean(confidences)) if confidences else 0.75
        text = full_text.text.strip()
        return text, avg_conf

    def read_zones_from_full_page(
        self,
        rgb: np.ndarray,
        zones_spec: Dict[str, Any],
        margin_frac: float = 0.018,
    ) -> Dict[str, Tuple[str, float]]:
        """
        Single document_text_detection on the full page, then assign each word to the
        form zone with largest pixel overlap. Usually beats per-crop OCR on Arabic forms.
        """
        out: Dict[str, Tuple[str, float]] = {k: ("", 0.0) for k in zones_spec}

        if rgb is None or rgb.size == 0:
            return out

        ih, iw = rgb.shape[:2]
        if max(ih, iw) < 1100:
            scale = 1100.0 / max(ih, iw)
            rgb = cv2.resize(
                rgb,
                (int(iw * scale), int(ih * scale)),
                interpolation=cv2.INTER_CUBIC,
            )
            ih, iw = rgb.shape[:2]

        def zone_rect(z: Dict[str, Any]) -> Tuple[int, int, int, int]:
            y1 = int(z["y"][0] * ih)
            y2 = int(z["y"][1] * ih)
            x1 = int(z["x"][0] * iw)
            x2 = int(z["x"][1] * iw)
            mx = int(margin_frac * iw)
            my = int(margin_frac * ih)
            return (
                max(0, x1 - mx),
                max(0, y1 - my),
                min(iw, x2 + mx),
                min(ih, y2 + my),
            )

        zone_boxes = {k: zone_rect(cast(Dict[str, Any], z)) for k, z in zones_spec.items()}

        def overlap_area(
            px1: int, py1: int, px2: int, py2: int,
            zx1: int, zy1: int, zx2: int, zy2: int,
        ) -> int:
            ix1 = max(px1, zx1)
            iy1 = max(py1, zy1)
            ix2 = min(px2, zx2)
            iy2 = min(py2, zy2)
            if ix2 <= ix1 or iy2 <= iy1:
                return 0
            return (ix2 - ix1) * (iy2 - iy1)

        img_bytes = self._ndarray_to_bytes(rgb)
        image = vision.Image(content=img_bytes)
        try:
            response = self.client.document_text_detection(image=image)
        except Exception as e:
            print(f"  [vision_ocr][ERROR] full-page API failed: {e}")
            return out

        if response.error.message:
            print(f"  [vision_ocr][ERROR] {response.error.message}")
            return out

        fta = response.full_text_annotation
        if not fta or not fta.pages:
            return out

        accum: Dict[str, List[Tuple[str, float]]] = {k: [] for k in zone_boxes}

        for page in fta.pages:
            for block in page.blocks:
                for para in block.paragraphs:
                    for word in para.words:
                        verts = list(word.bounding_box.vertices)
                        if not verts:
                            continue
                        px1 = min(int(v.x) for v in verts)
                        py1 = min(int(v.y) for v in verts)
                        px2 = max(int(v.x) for v in verts)
                        py2 = max(int(v.y) for v in verts)
                        wt = "".join(sym.text for sym in word.symbols).strip()
                        if not wt:
                            continue
                        symc = [
                            float(getattr(sym, "confidence", 0.0) or 0.0)
                            for sym in word.symbols
                        ]
                        wc = float(np.mean(symc)) if symc else 0.75

                        best_k: Optional[str] = None
                        best_ov = 0
                        for zk, zb in zone_boxes.items():
                            ov = overlap_area(px1, py1, px2, py2, zb[0], zb[1], zb[2], zb[3])
                            if ov > best_ov:
                                best_ov = ov
                                best_k = zk
                        if best_k is not None and best_ov > 0:
                            accum[best_k].append((wt, wc))

        for k in zone_boxes:
            parts = accum[k]
            if not parts:
                continue
            words = [p[0] for p in parts]
            confs = [p[1] for p in parts]
            text = " ".join(words).strip()
            cmean = float(np.mean(confs)) if confs else 0.75
            out[k] = (text, cmean)

        return out

    def read_file(self, image_path: str) -> Tuple[str, float]:
        """
        Run Google Vision OCR on a full image file.
        Returns (text, confidence).
        """
        with open(image_path, 'rb') as f:
            content = f.read()
        image = vision.Image(content=content)

        try:
            response = self.client.document_text_detection(image=image)
        except Exception as e:
            print(f"  [vision_ocr][ERROR] {e}")
            return "", 0.0

        if response.error.message:
            print(f"  [vision_ocr][ERROR] {response.error.message}")
            return "", 0.0

        full_text = response.full_text_annotation
        if not full_text or not full_text.text:
            return "", 0.0

        confidences = []
        for page in full_text.pages:
            for block in page.blocks:
                for para in block.paragraphs:
                    for word in para.words:
                            for sym in word.symbols:
                                conf = getattr(sym, 'confidence', 0.0)
                                if conf > 0:
                                    confidences.append(float(conf))

        avg_conf = float(np.mean(confidences)) if confidences else 0.75
        return full_text.text.strip(), avg_conf

    # ── Arabic / English field post-processing ────────────────────────────────
    @staticmethod
    def extract_field(text: str, field: str) -> str:
        """
        Post-process Vision API output for a specific field.
        Vision returns the whole visible text — we extract the relevant part.
        """
        from src.arabic_preprocess import (  # type: ignore
            extract_arabic_name,
            extract_arabic_date,
            extract_arabic_id,
        )
        if field == 'name':
            return extract_arabic_name(text)
        elif field == 'date':
            return extract_arabic_date(text)
        elif field == 'id':
            return extract_arabic_id(text)
        elif field == 'stamp':
            return text.strip()
        return text.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Convenience: lazy singleton
# ─────────────────────────────────────────────────────────────────────────────
_VISION_INSTANCE: Optional["VisionOCR"] = None
_WARNED_NO_PACKAGE = False
_WARNED_NO_CREDS = False


def resolve_vision_credentials_path(explicit: Optional[str] = None) -> Optional[str]:
    """
    Pick a service-account JSON path: explicit arg, forced override, env vars,
    then well-known filenames in the project root.
    """
    candidates: list[Optional[str]] = [
        explicit,
        _FORCED_CREDENTIALS_PATH,
        os.environ.get("GOOGLE_VISION_CREDENTIALS"),
        os.environ.get("GCP_SERVICE_ACCOUNT_JSON"),
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    for name in _DEFAULT_KEY_FILENAMES:
        p = os.path.join(_PROJECT_ROOT, name)
        if os.path.isfile(p):
            return os.path.abspath(p)
    return None


def set_vision_credentials(path: Optional[str]) -> None:
    """
    Call before OCR if you use a key file outside default discovery.
    Passing None clears the override (env / project-root files still work).
    """
    global _FORCED_CREDENTIALS_PATH, _VISION_INSTANCE
    _FORCED_CREDENTIALS_PATH = os.path.abspath(path) if path and os.path.isfile(path) else None
    _VISION_INSTANCE = None


def reset_vision_ocr_client() -> None:
    """Drop cached client (e.g. after switching credentials)."""
    global _VISION_INSTANCE
    _VISION_INSTANCE = None


def get_vision_ocr(credentials_path: Optional[str] = None) -> Optional["VisionOCR"]:
    """
    Returns a cached VisionOCR instance, or None if Vision is unavailable
    or credentials are missing.
    """
    global _VISION_INSTANCE, _WARNED_NO_PACKAGE, _WARNED_NO_CREDS
    if _VISION_INSTANCE is not None:
        return _VISION_INSTANCE

    if not VISION_AVAILABLE:
        if not _WARNED_NO_PACKAGE:
            print("[vision_ocr] google-cloud-vision not installed. "
                  "Run: pip install google-cloud-vision")
            _WARNED_NO_PACKAGE = True
        return None

    path = resolve_vision_credentials_path(credentials_path)
    if not path:
        if not _WARNED_NO_CREDS:
            print(
                "[vision_ocr] No Google Vision credentials found.\n"
                "  Place a service-account JSON in the project folder as one of:\n"
                f"    {', '.join(_DEFAULT_KEY_FILENAMES)}\n"
                "  Or set: GOOGLE_APPLICATION_CREDENTIALS, GOOGLE_VISION_CREDENTIALS, "
                "or GCP_SERVICE_ACCOUNT_JSON\n"
                "  (Enable Cloud Vision API for that GCP project.)"
            )
            _WARNED_NO_CREDS = True
        return None

    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = path

    try:
        _VISION_INSTANCE = VisionOCR(credentials_path=path)
        return _VISION_INSTANCE
    except Exception as e:
        print(f"[vision_ocr][WARN] Could not init Vision API: {e}")
        return None
