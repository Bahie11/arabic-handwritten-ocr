"""
danaya_client.py
----------------
Danaya AI REST API client for document authenticity detection.

Danaya detects:
  - Image/document tampering (pixel-level manipulation)
  - AI-generated / deepfake content
  - Cryptographic seal validation

API: https://api.danaya.tech
Docs: https://danaya.tech/docs

Setup:
  $env:DANAYA_API_KEY = "your_key_here"
  OR pass api_key= directly to DanayaClient(api_key=...)

Free tier: 100 checks/month

"""

import os
import io
import base64
import json
import time
import hashlib
from typing import List, Dict, Any, Optional, Tuple, Set, cast
import numpy as np  # type: ignore
import cv2  # type: ignore

try:
    import requests  # type: ignore
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False
    print("[danaya] requests not installed — run: pip install requests")

# ── Constants ─────────────────────────────────────────────────────────────────
DANAYA_BASE_URL = "https://api.danaya.tech/v1"
DANAYA_TIMEOUT  = 30   # seconds


class DanayaResult:
    """Structured result from Danaya API or local fallback."""

    def __init__(self, data: Dict[str, Any]):
        self.is_authentic          = data.get("is_authentic", None)
        self.tamper_probability    = float(data.get("tamper_probability", 0.0))
        self.ai_generated_prob     = float(data.get("ai_generated_probability", 0.0))
        self.seal_valid            = data.get("seal_valid", False)
        self.flags                 = data.get("flags", [])
        self.provider              = data.get("provider", "danaya")
        self.raw                   = data

    @property
    def risk_level(self) -> str:
        score = max(self.tamper_probability, self.ai_generated_prob)
        if score >= 0.75:  return "CRITICAL"
        if score >= 0.50:  return "HIGH"
        if score >= 0.25:  return "MEDIUM"
        return "LOW"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_authentic":           self.is_authentic,
            "tamper_probability":     round(float(self.tamper_probability), 4),  # type: ignore
            "ai_generated_probability": round(float(self.ai_generated_prob), 4),   # type: ignore
            "seal_valid":             self.seal_valid,
            "risk_level":             self.risk_level,
            "flags":                  self.flags,
            "provider":               self.provider,
        }

    def __repr__(self):
        return (f"DanayaResult(tamper={self.tamper_probability:.2f}, "
                f"ai_gen={self.ai_generated_prob:.2f}, risk={self.risk_level})")


class DanayaClient:
    """
    Danaya AI API Client.
    Falls back to a local heuristic analyser if no API key is set.
    """

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("DANAYA_API_KEY", "")
        if not self.api_key:
            print("[danaya][WARN] No API key. Falling back to local heuristics.\n"
                  "  Get a free key at https://danaya.tech and set:\n"
                  "  $env:DANAYA_API_KEY='your_key_here'")
        else:
            key_preview = str(self.api_key)[:8]  # type: ignore
            print(f"[danaya] API client initialised (key: {key_preview}...)")  # type: ignore

    # ── Internal helpers ──────────────────────────────────────────────────────
    def _to_base64(self, image_path: str) -> str:
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type":  "application/json",
            "Accept":        "application/json",
        }

    # ── Danaya REST API ───────────────────────────────────────────────────────
    def analyse_image(self, image_path: str) -> DanayaResult:
        """
        Send an image to Danaya API for authenticity analysis.
        Falls back to local heuristics if API is unavailable or key is missing.
        """
        if not self.api_key or not REQUESTS_AVAILABLE:
            return self._local_heuristic(image_path)

        try:
            b64 = self._to_base64(image_path)
            payload = {
                "image":   b64,
                "options": {
                    "detect_tamper":    True,
                    "detect_ai":        True,
                    "check_seal":       False,   # no seal pre-registered
                }
            }
            resp = requests.post(
                f"{DANAYA_BASE_URL}/detect",
                headers=self._headers(),
                json=payload,
                timeout=DANAYA_TIMEOUT,
            )
            if resp.status_code == 200:
                data = resp.json()
                data["provider"] = "danaya_api"
                print(f"  [danaya API] {image_path} → {data.get('tamper_probability', '?')} tamper")
                return DanayaResult(data)
            else:
                print(f"  [danaya][WARN] API returned {resp.status_code}: {resp.text[:200]}")
                return self._local_heuristic(image_path)

        except Exception as e:
            print(f"  [danaya][WARN] API call failed ({e}), using local fallback")
            return self._local_heuristic(image_path)

    # ── Local heuristic fallback ──────────────────────────────────────────────
    def _local_heuristic(self, image_path: str) -> DanayaResult:
        """
        Local image forensics heuristics when API is unavailable.
        Checks: ELA (Error Level Analysis), noise patterns, metadata.
        """
        flags = []
        tamper_score: float = 0.0
        ai_score: float     = 0.0

        try:
            img = cv2.imread(image_path)
            if img is None:
                raise FileNotFoundError(image_path)

            h, w = img.shape[:2]

            # ── 1. ELA (Error Level Analysis) ────────────────────────────────
            # Re-save at known quality and measure diff
            tmp_path = image_path + ".ela_tmp.jpg"
            cv2.imwrite(tmp_path, img, [cv2.IMWRITE_JPEG_QUALITY, 75])
            ela_img  = cv2.imread(tmp_path)
            os.remove(tmp_path)

            diff     = cv2.absdiff(img, ela_img).astype(np.float32)
            ela_mean = diff.mean()
            ela_std  = diff.std()

            # High ELA std = regions with different compression history = tampered
            if ela_std > 18.0:
                tamper_score += 0.35  # type: ignore
                flags.append(f"ELA anomaly (std={ela_std:.1f})")
            if ela_mean > 12.0:
                tamper_score += 0.15  # type: ignore
                flags.append(f"ELA mean elevated ({ela_mean:.1f})")

            # ── 2. Noise analysis ─────────────────────────────────────────────
            gray     = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            laplacian_var = cv2.Laplacian(gray, cv2.CV_64F).var()

            # Very high Laplacian var = possible sharpening after editing
            if laplacian_var > 5000:
                tamper_score += 0.15  # type: ignore
                flags.append(f"Sharpening artefact detected (lap_var={laplacian_var:.0f})")

            # ── 3. Block artefact detection ───────────────────────────────────
            # Uniform 8×8 JPEG block artefacts indicate multiple save cycles
            blocks = []
            for y in range(0, h - 8, 8):
                for x in range(0, w - 8, 8):
                    block = gray[y:y+8, x:x+8].astype(float)
                    blocks.append(block.std())
            if blocks:
                block_std = np.std(blocks)
                if block_std < 4.0:
                    tamper_score += 0.10  # type: ignore
                    flags.append("Block uniformity artefact")

            # ── 4. Colour histogram abnormality ──────────────────────────────
            for c in range(3):
                hist = cv2.calcHist([img], [c], None, [256], [0, 256])
                # Comb pattern in histogram = histogram equalisation applied
                zero_bins = np.sum(hist == 0)
                if zero_bins > 100:
                    ai_score += 0.10  # type: ignore
                    flags.append(f"Histogram comb pattern (ch={c})")
                    break

            # ── 5. File size vs resolution ratio ─────────────────────────────
            file_size = os.path.getsize(image_path)
            px_count  = h * w
            bpp       = (file_size * 8) / px_count   # bits per pixel
            # Very low bpp for a medical document → heavy re-compression
            if bpp < 0.5:
                tamper_score += 0.10  # type: ignore
                flags.append(f"Heavy re-compression (bpp={bpp:.2f})")

        except Exception as e:
            flags.append(f"Heuristic error: {e}")

        tamper_score = min(tamper_score, 1.0)
        ai_score     = min(ai_score,     1.0)
        is_authentic = tamper_score < 0.4 and ai_score < 0.3

        return DanayaResult({
            "is_authentic":            is_authentic,
            "tamper_probability":      tamper_score,
            "ai_generated_probability": ai_score,
            "seal_valid":              False,
            "flags":                   flags,
            "provider":                "local_heuristic",
        })


# ── Singleton ─────────────────────────────────────────────────────────────────
_CLIENT: Optional[DanayaClient] = None

def get_danaya_client(api_key: Optional[str] = None) -> DanayaClient:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = DanayaClient(api_key=api_key)
    return _CLIENT
