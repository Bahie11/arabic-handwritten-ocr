"""
preprocess.py
-------------
Image preprocessing pipeline for medical claim form images.
Applies noise reduction, contrast enhancement, and normalization
to prepare images for the CNN+RNN extraction model.
"""

import cv2  # type: ignore
import numpy as np  # type: ignore
from PIL import Image  # type: ignore
import torch  # type: ignore
from torchvision import transforms  # type: ignore
import os
from typing import Tuple, List, Dict, Any, Optional

# ImageNet normalization constants
IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD  = [0.229, 0.224, 0.225]

IMG_SIZE = (512, 512)  # Fixed input size for CNN (balanced speed/accuracy on CPU)

# ─────────────────────────────────────────────────────────────────────────────
# Core Transform Pipeline
# ─────────────────────────────────────────────────────────────────────────────
def get_transform(augment: bool = False):
    """
    Returns a torchvision transform pipeline.
    augment=True adds random flips/colour jitter for training.
    """
    ops = []

    if augment:
        ops += [
            transforms.RandomHorizontalFlip(p=0.3),
            transforms.ColorJitter(brightness=0.3, contrast=0.3,
                                   saturation=0.2, hue=0.05),
            transforms.RandomAffine(degrees=3, translate=(0.02, 0.02),
                                    scale=(0.95, 1.05)),
        ]

    ops += [
        transforms.Resize(IMG_SIZE),
        transforms.ToTensor(),
        transforms.Normalize(mean=IMAGENET_MEAN, std=IMAGENET_STD),
    ]
    return transforms.Compose(ops)


# ─────────────────────────────────────────────────────────────────────────────
# OpenCV-based Enhancement
# ─────────────────────────────────────────────────────────────────────────────
def enhance_image(img_bgr: np.ndarray) -> np.ndarray:
    """
    Enhances a BGR OpenCV image:
      1. Gaussian blur to reduce camera noise
      2. CLAHE on L channel (converts to LAB) for contrast
      3. Sharpen with unsharp mask
    Returns enhanced BGR image.
    """
    # Step 1: light Gaussian denoise
    blurred = cv2.GaussianBlur(img_bgr, (3, 3), 0)

    # Step 2: CLAHE contrast enhancement (works on L channel in LAB)
    lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    l_ch = clahe.apply(l_ch)
    lab = cv2.merge([l_ch, a_ch, b_ch])
    enhanced = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)

    # Step 3: Unsharp mask sharpening
    gaussian = cv2.GaussianBlur(enhanced, (9, 9), 10.0)
    sharpened = cv2.addWeighted(enhanced, 1.5, gaussian, -0.5, 0)

    return sharpened


def deskew_image(img_bgr: np.ndarray) -> np.ndarray:
    """
    Detects the dominant text angle and deskews the image.
    Useful for hand-held photo shots of forms.
    """
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.bitwise_not(gray)
    thresh = cv2.threshold(gray, 0, 255,
                           cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 10:
        return img_bgr
    angle = cv2.minAreaRect(coords)[-1]
    # minAreaRect returns angles in [-90, 0); correct to (-45, 45]
    if angle < -45:
        angle = 90 + angle
    (h, w) = img_bgr.shape[:2]
    center = (w // 2, h // 2)
    M = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(img_bgr, M, (w, h),
                              flags=cv2.INTER_CUBIC,
                              borderMode=cv2.BORDER_REPLICATE)
    return rotated


# ─────────────────────────────────────────────────────────────────────────────
# Full Preprocessing Function
# ─────────────────────────────────────────────────────────────────────────────
def preprocess_image(image_path: str,
                     augment: bool = False) -> Tuple[torch.Tensor, np.ndarray]:
    """
    Full preprocessing for a single report image.

    Args:
        image_path: Path to the PNG/JPG report image.
        augment:    Whether to apply training augmentations.

    Returns:
        tensor: Float tensor of shape (3, 1024, 1024) ready for CNN.
        rgb_np: Enhanced RGB numpy array (for OCR cropping later).
    """
    # Load with OpenCV (BGR)
    img_bgr = cv2.imread(image_path)
    if img_bgr is None:
        raise FileNotFoundError(f"Cannot load image: {image_path}")

    # Enhance: denoise + CLAHE + sharpen
    img_bgr = enhance_image(img_bgr)

    # Deskew (useful for hand-held photos)
    img_bgr = deskew_image(img_bgr)

    # Convert to RGB for PIL / torchvision
    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(img_rgb)

    # Apply transform pipeline
    transform = get_transform(augment=augment)
    tensor = transform(pil_img)  # (3, H, W)

    # Keep enhanced RGB numpy array at original resolution for OCR
    rgb_np = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)

    return tensor, rgb_np


def load_reports_folder(reports_dir: str,
                        augment: bool = False) -> List[Dict[str, Any]]:
    """
    Loads all PNG/JPG images from a reports directory.

    Returns list of dicts:
      { 'path': str, 'tensor': Tensor, 'rgb': np.ndarray }
    """
    supported = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff'}
    items = []
    for fname in sorted(os.listdir(reports_dir)):
        ext = os.path.splitext(fname)[1].lower()
        if ext not in supported:
            continue
        fpath = os.path.join(reports_dir, fname)
        try:
            tensor, rgb_np = preprocess_image(fpath, augment=augment)
            items.append({'path': fpath, 'filename': fname,
                          'tensor': tensor, 'rgb': rgb_np})
        except Exception as e:
            print(f"[WARN] Skipping {fname}: {e}")
    print(f"[preprocess] Loaded {len(items)} images from '{reports_dir}'")
    return items
