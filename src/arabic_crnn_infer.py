"""
arabic_crnn_infer.py
--------------------
Loads the Arabic CRNN trained via train_arabic_ocr.py and runs line OCR on crops.

The extraction pipeline must feed **raw RGB** crops (same domain as training scans),
not binarized enhanced images.
"""

from __future__ import annotations

import json
import os
import sys
from typing import List, Optional, Tuple

import cv2  # type: ignore
import numpy as np  # type: ignore
import torch  # type: ignore

_PKG_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PKG_ROOT not in sys.path:
    sys.path.insert(0, _PKG_ROOT)

from train_arabic_ocr import ArabicCRNN, decode_prediction  # noqa: E402

_TARGET_H = 64
_TARGET_W = 256
# Finer horizontal bands so line-trained CRNN sees ~one text line per strip
_STRIP_MAX_H = 40
_STRIP_OVERLAP = 14
# Very wide crops (form zones): run CRNN on overlapping horizontal tiles
_TILE_W = 320
_TILE_STEP = 200

_engine: Optional["ArabicCRNNEngine"] = None
_load_tried = False


class ArabicCRNNEngine:
    def __init__(self, ckpt_path: str, charset_path: Optional[str], device: str) -> None:
        self.device = device
        ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
        char_list: Optional[List[str]] = ckpt.get("char_list")
        if not char_list and charset_path and os.path.isfile(charset_path):
            with open(charset_path, encoding="utf-8") as f:
                char_list = json.load(f)
        if not char_list:
            raise ValueError("Checkpoint missing char_list and charset.json not found")
        self.char_list = char_list
        nc = int(ckpt.get("num_classes", len(char_list)))
        self.model = ArabicCRNN(nc, rnn_hidden=256, rnn_layers=2, dropout=0.3)
        self.model.load_state_dict(ckpt["state_dict"])
        self.model.to(device)
        self.model.eval()

    def _horizontal_strips(self, gray: np.ndarray) -> List[np.ndarray]:
        h, _w = gray.shape[:2]
        if h <= _STRIP_MAX_H:
            return [gray]
        strips: List[np.ndarray] = []
        y = 0
        while y < h:
            y2 = min(y + _STRIP_MAX_H, h)
            strips.append(gray[y:y2, :])
            if y2 >= h:
                break
            y = max(0, y2 - _STRIP_OVERLAP)
        return strips

    def _tiles_wide_strip(self, gray_strip: np.ndarray) -> List[np.ndarray]:
        _h, w = gray_strip.shape[:2]
        if w <= _TILE_W + 30:
            return [gray_strip]
        tiles: List[np.ndarray] = []
        x = 0
        while x < w:
            x2 = min(w, x + _TILE_W)
            tiles.append(gray_strip[:, x:x2])
            if x2 >= w:
                break
            x += _TILE_STEP
        return tiles

    @staticmethod
    def _gray(rgb: np.ndarray) -> np.ndarray:
        if rgb.ndim == 2:
            return rgb
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    def _to_tensor(self, gray: np.ndarray) -> torch.Tensor:
        h, w = gray.shape[:2]
        new_w = int(w * _TARGET_H / max(h, 1))
        new_w = max(1, min(new_w, _TARGET_W))
        resized = cv2.resize(gray, (new_w, _TARGET_H), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((_TARGET_H, _TARGET_W), dtype=np.uint8)
        canvas[:, :new_w] = resized
        t = torch.from_numpy(canvas.astype(np.float32) / 255.0).unsqueeze(0).unsqueeze(0)
        return t

    @torch.inference_mode()
    def read_crop(self, rgb: np.ndarray) -> Tuple[str, float]:
        if rgb is None or rgb.size == 0:
            return "", 0.0
        gray = self._gray(rgb)
        strips = self._horizontal_strips(gray)
        parts: List[str] = []
        confs: List[float] = []
        for g in strips:
            for tile in self._tiles_wide_strip(g):
                x = self._to_tensor(tile).to(self.device, non_blocking=True)
                out = self.model(x)
                pred = out.argmax(2).squeeze(0)
                text = decode_prediction(pred.tolist(), self.char_list)
                conf = float(torch.exp(out.max(dim=2).values).mean().cpu())
                if text.strip():
                    parts.append(text.strip())
                    confs.append(conf)
        if not parts:
            return "", 0.0
        return " ".join(parts), float(np.mean(confs))


def get_arabic_crnn_engine() -> Optional[ArabicCRNNEngine]:
    global _engine, _load_tried
    if _load_tried:
        return _engine
    _load_tried = True
    weights_dir = os.path.join(_PKG_ROOT, "weights", "arabic_ocr")
    ckpt = os.path.join(weights_dir, "best_arabic_ocr.pth")
    cs = os.path.join(weights_dir, "charset.json")
    report = os.path.join(weights_dir, "training_report.json")

    if not os.path.isfile(ckpt):
        print(f"[arabic_crnn_infer] No weights at {ckpt} -- Arabic CRNN disabled")
        _engine = None
        return None

    # Quality gate: check training report CER before loading
    MAX_CER_THRESHOLD = 0.50  # only use CRNN if CER < 50%
    if os.path.isfile(report):
        try:
            with open(report, encoding="utf-8") as f:
                rpt = json.load(f)
            best_cer = rpt.get("results", {}).get("best_val_cer", 1.0)
            if best_cer >= MAX_CER_THRESHOLD:
                print(f"[arabic_crnn_infer] CRNN quality too low (CER={best_cer:.1%} >= {MAX_CER_THRESHOLD:.0%})")
                print(f"[arabic_crnn_infer] CRNN DISABLED -- retrain with lower CER to enable")
                _engine = None
                return None
            print(f"[arabic_crnn_infer] Quality check passed (CER={best_cer:.1%})")
        except Exception:
            pass  # if report unreadable, still try to load

    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        _engine = ArabicCRNNEngine(ckpt, cs if os.path.isfile(cs) else None, device)
        print(f"[arabic_crnn_infer] Loaded Arabic CRNN ({len(_engine.char_list)} classes) on {device}")
    except Exception as e:
        print(f"[arabic_crnn_infer] Load failed: {e}")
        _engine = None
    return _engine

