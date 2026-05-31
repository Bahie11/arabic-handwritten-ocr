"""
cnn_backbone.py
---------------
Multi-stage CNN architecture for medical claim form feature extraction.

CNN-1: FieldCNN       – Lightweight 5-layer ConvNet for fast local features
CNN-2: DeepCNN        – ResNet-18 pretrained backbone, fine-tuned
CNN-3: FPNHead        – Feature Pyramid Network head for multi-scale field detection
Final: CombinedCNN    – Fuses all three into a unified feature map
"""

import torch  # type: ignore
import torch.nn as nn  # type: ignore
import torch.nn.functional as F  # type: ignore
from torchvision import models  # type: ignore


# ─────────────────────────────────────────────────────────────────────────────
# CNN-1: FieldCNN — Lightweight 5-layer ConvNet
# ─────────────────────────────────────────────────────────────────────────────
class ConvBNReLU(nn.Module):
    """Conv2d → BatchNorm2d → ReLU block."""
    def __init__(self, in_ch, out_ch, kernel=3, stride=1, padding=1):
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv2d(in_ch, out_ch, kernel, stride, padding, bias=False),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
        )

    def forward(self, x):
        return self.block(x)


class FieldCNN(nn.Module):
    """
    CNN-1: 5-stage lightweight convolutional backbone.
    Input:  (B, 3, 1024, 1024)
    Output: (B, 256, 32, 32)  — (downsample ×32)
    """
    def __init__(self):
        super().__init__()
        self.stage1 = nn.Sequential(          # → (B, 32, 512, 512)
            ConvBNReLU(3,  32, stride=2),
            ConvBNReLU(32, 32),
        )
        self.stage2 = nn.Sequential(          # → (B, 64, 256, 256)
            ConvBNReLU(32, 64, stride=2),
            ConvBNReLU(64, 64),
        )
        self.stage3 = nn.Sequential(          # → (B, 128, 128, 128)
            ConvBNReLU(64, 128, stride=2),
            ConvBNReLU(128, 128),
        )
        self.stage4 = nn.Sequential(          # → (B, 256, 64, 64)
            ConvBNReLU(128, 256, stride=2),
            ConvBNReLU(256, 256),
        )
        self.stage5 = nn.Sequential(          # → (B, 256, 32, 32)
            ConvBNReLU(256, 256, stride=2),
            ConvBNReLU(256, 256),
        )
        self.dropout = nn.Dropout2d(p=0.2)

    def forward(self, x):
        x = self.stage1(x)
        x = self.stage2(x)
        x = self.stage3(x)
        x = self.stage4(x)
        x = self.stage5(x)
        x = self.dropout(x)
        return x          # (B, 256, 32, 32)

    def get_intermediates(self, x):
        """Return intermediate feature maps for FPN."""
        s1 = self.stage1(x)
        s2 = self.stage2(s1)
        s3 = self.stage3(s2)
        s4 = self.stage4(s3)
        s5 = self.stage5(s4)
        return s3, s4, s5   # 128×, 64×, 32× spatial resolutions


# ─────────────────────────────────────────────────────────────────────────────
# CNN-2: DeepCNN — Pretrained ResNet-18 backbone
# ─────────────────────────────────────────────────────────────────────────────
class DeepCNN(nn.Module):
    """
    CNN-2: Fine-tuned ResNet-18 feature extractor.
    Input:  (B, 3, 1024, 1024)
    Output feature maps at 4 scales returned by get_features():
      C2 (B, 64,  256, 256)
      C3 (B, 128, 128, 128)
      C4 (B, 256,  64,  64)
      C5 (B, 512,  32,  32)
    """
    def __init__(self, pretrained: bool = True):
        super().__init__()
        backbone = models.resnet18(
            weights=models.ResNet18_Weights.DEFAULT if pretrained else None
        )
        # Strip global pool and FC head
        self.layer0 = nn.Sequential(backbone.conv1, backbone.bn1,
                                    backbone.relu, backbone.maxpool)
        self.layer1 = backbone.layer1   # 64ch
        self.layer2 = backbone.layer2   # 128ch
        self.layer3 = backbone.layer3   # 256ch
        self.layer4 = backbone.layer4   # 512ch
        self.dropout = nn.Dropout2d(p=0.3)

    def forward(self, x):
        c1 = self.layer0(x)         # (B, 64, 256, 256) for 1024 input
        c2 = self.layer1(c1)        # (B, 64,  256, 256)
        c3 = self.layer2(c2)        # (B, 128, 128, 128)
        c4 = self.layer3(c3)        # (B, 256,  64,  64)
        c5 = self.layer4(c4)        # (B, 512,  32,  32)
        c5 = self.dropout(c5)
        return c2, c3, c4, c5

    def get_final(self, x):
        _, _, _, c5 = self.forward(x)
        return c5                   # (B, 512, 32, 32)


# ─────────────────────────────────────────────────────────────────────────────
# CNN-3: FPNHead — Feature Pyramid for multi-scale detection
# ─────────────────────────────────────────────────────────────────────────────
class FPNHead(nn.Module):
    """
    CNN-3: Feature Pyramid Network that fuses multi-scale features from
    DeepCNN into a single unified feature map (P3 level, 1/8 stride).
    Input:  c2, c3, c4, c5 from DeepCNN
    Output: (B, 256, 128, 128)
    """
    def __init__(self, in_channels=(64, 128, 256, 512), out_ch=256):
        super().__init__()
        # Lateral 1×1 convs to unify channel dims
        self.lat2 = nn.Conv2d(in_channels[0], out_ch, 1)
        self.lat3 = nn.Conv2d(in_channels[1], out_ch, 1)
        self.lat4 = nn.Conv2d(in_channels[2], out_ch, 1)
        self.lat5 = nn.Conv2d(in_channels[3], out_ch, 1)

        # 3×3 smooth convs
        self.smooth = nn.Sequential(
            nn.Conv2d(out_ch, out_ch, 3, padding=1),
            nn.BatchNorm2d(out_ch),
            nn.ReLU(inplace=True),
        )

    def _upsample_add(self, x, y):
        return F.interpolate(x, size=y.shape[-2:],
                             mode='nearest') + y

    def forward(self, c2, c3, c4, c5):
        p5 = self.lat5(c5)
        p4 = self._upsample_add(p5, self.lat4(c4))
        p3 = self._upsample_add(p4, self.lat3(c3))
        p2 = self._upsample_add(p3, self.lat2(c2))  # (B, 256, 128, 128)
        return self.smooth(p2)


# ─────────────────────────────────────────────────────────────────────────────
# Combined CNN: Fuses FieldCNN + DeepCNN + FPN
# ─────────────────────────────────────────────────────────────────────────────
class CombinedCNN(nn.Module):
    """
    Full CNN backbone combining all three CNNs.
    Input:  (B, 3, H, W)  — supports any H/W divisible by 32
    Output: (B, 512, 16, 16)  — fixed spatial output via adaptive pooling

    Architecture:
      FieldCNN  → (B, 256, H/32, W/32)  → pool → (B, 256, 16, 16)
      DeepCNN   → (B, 512, H/32, W/32)  → pool → (B, 512, 16, 16)
      FPNHead   → (B, 256, H/8,  W/8)   → pool → (B, 256, 16, 16)
      Concat all → (B, 1024, 16, 16) → 1×1 conv → (B, 512, 16, 16)
    """
    GRID = 16  # fixed output spatial size (input-size agnostic)

    def __init__(self, pretrained: bool = True):
        super().__init__()
        self.field_cnn  = FieldCNN()
        self.deep_cnn   = DeepCNN(pretrained=pretrained)
        self.fpn        = FPNHead()

        # Fusion: 256 + 512 + 256 = 1024 → 512
        self.fusion = nn.Sequential(
            nn.Conv2d(1024, 512, kernel_size=1, bias=False),
            nn.BatchNorm2d(512),
            nn.ReLU(inplace=True),
            nn.Dropout2d(p=0.25),
        )

    def forward(self, x):
        g = self.GRID

        # CNN-1: FieldCNN → adaptive pool to (g, g)
        f1 = self.field_cnn(x)                              # (B, 256, ?, ?)
        f1 = F.adaptive_avg_pool2d(f1, (g, g))              # (B, 256, g, g)

        # CNN-2: DeepCNN (c5) → adaptive pool to (g, g)
        c2, c3, c4, c5 = self.deep_cnn(x)
        f2 = F.adaptive_avg_pool2d(c5, (g, g))              # (B, 512, g, g)

        # CNN-3: FPN → adaptive pool to (g, g)
        fpn_out = self.fpn(c2, c3, c4, c5)                  # (B, 256, ?, ?)
        f3 = F.adaptive_avg_pool2d(fpn_out, (g, g))         # (B, 256, g, g)

        # Fuse all three
        fused = torch.cat([f1, f2, f3], dim=1)              # (B, 1024, g, g)
        out   = self.fusion(fused)                           # (B, 512,  g, g)
        return out
