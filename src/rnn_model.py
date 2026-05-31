"""
rnn_model.py
------------
RNN sequence models that operate on CNN spatial feature maps.

RNN-1: SequenceLocator  – BiLSTM that reads rows of the feature map
                          and predicts vertical position of each key field
RNN-2: FieldClassifier  – Stacked GRU that classifies each row-strip
                          as: name | date | id | stamp | other
Full model: FieldRNN    – Combines both and outputs bounding box proposals
"""

import torch  # type: ignore
import torch.nn as nn  # type: ignore
import torch.nn.functional as F  # type: ignore
from typing import List, Dict, Any, Tuple, Optional, cast

# Field label indices
FIELD_LABELS = {
    'name':  0,
    'date':  1,
    'id':    2,
    'stamp': 3,
    'other': 4,
}
NUM_CLASSES = len(FIELD_LABELS)  # 5


# ─────────────────────────────────────────────────────────────────────────────
# RNN-1: SequenceLocator – BiLSTM over feature map rows
# ─────────────────────────────────────────────────────────────────────────────
class SequenceLocator(nn.Module):
    """
    RNN-1: Bidirectional LSTM.

    Treats each column of the CNN feature map as a time step and
    processes the spatial sequence to generate a per-row context vector.

    Input:  feature_map  (B, C, H, W)  — e.g. (B, 512, 32, 32)
    Output: (B, H, 2*hidden)           — contextualised row embeddings
    """
    def __init__(self, input_size: int = 512,
                 hidden_size: int = 256,
                 num_layers: int = 3,
                 dropout: float = 0.3):
        super().__init__()
        self.hidden_size = hidden_size
        self.num_layers  = num_layers

        # Project spatial features into sequence features
        self.row_proj = nn.Linear(input_size, input_size)

        self.bilstm = nn.LSTM(
            input_size=input_size,
            hidden_size=hidden_size,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.layer_norm = nn.LayerNorm(2 * hidden_size)
        self.dropout    = nn.Dropout(dropout)

    def forward(self, feature_map: torch.Tensor) -> torch.Tensor:
        """
        feature_map: (B, C, H, W)
        Returns:     (B, H, 2*hidden_size)
        """
        B, C, H, W = feature_map.shape

        # Average pool along W to compress columns → (B, C, H)
        x = feature_map.mean(dim=3)          # (B, C, H)
        x = x.permute(0, 2, 1)              # (B, H, C) — sequence of rows

        # Project
        x = self.row_proj(x)                 # (B, H, C)
        x = F.relu(x)
        x = self.dropout(x)

        # BiLSTM
        out, _ = self.bilstm(x)              # (B, H, 2*hidden)
        out = self.layer_norm(out)
        out = self.dropout(out)
        return out                            # (B, H, 2*hidden_size)


# ─────────────────────────────────────────────────────────────────────────────
# RNN-2: FieldClassifier – Stacked GRU for per-row field classification
# ─────────────────────────────────────────────────────────────────────────────
class FieldClassifier(nn.Module):
    """
    RNN-2: 3-layer stacked GRU.

    Takes the BiLSTM row embeddings and predicts a field class and
    bounding box coordinate (y_center, height) for each row.

    Input:  (B, H, 2*hidden_size)  — from SequenceLocator
    Output:
      logits:    (B, H, NUM_CLASSES)  — field type per row
      bbox_pred: (B, H, 2)            — (y_center_norm, height_norm)
    """
    def __init__(self, input_size: int = 512,  # 2*256
                 hidden_size: int = 256,
                 num_layers: int = 3,
                 dropout: float = 0.3):
        super().__init__()
        self.gru = nn.GRU(
            input_size=input_size,
            hidden_size=hidden_size,
            num_layers=num_layers,
            batch_first=True,
            bidirectional=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.layer_norm = nn.LayerNorm(2 * hidden_size)
        self.dropout    = nn.Dropout(dropout)

        # Classification head
        self.classifier = nn.Sequential(
            nn.Linear(2 * hidden_size, 128),
            nn.ReLU(inplace=True),
            nn.Dropout(0.3),
            nn.Linear(128, NUM_CLASSES),
        )

        # Bounding box regression head  (y_center_norm, height_norm) ∈ [0,1]
        self.bbox_head = nn.Sequential(
            nn.Linear(2 * hidden_size, 64),
            nn.ReLU(inplace=True),
            nn.Linear(64, 2),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor):
        """
        x: (B, H, input_size)
        """
        out, _ = self.gru(x)                 # (B, H, 2*hidden)
        out = self.layer_norm(out)
        out = self.dropout(out)

        logits    = self.classifier(out)      # (B, H, NUM_CLASSES)
        bbox_pred = self.bbox_head(out)       # (B, H, 2)
        return logits, bbox_pred


# ─────────────────────────────────────────────────────────────────────────────
# Combined FieldRNN: wraps both RNNs
# ─────────────────────────────────────────────────────────────────────────────
class FieldRNN(nn.Module):
    """
    End-to-end RNN pipeline combining SequenceLocator + FieldClassifier.

    Input:  feature_map (B, 512, 32, 32) from CombinedCNN
    Output:
      logits:    (B, 32, 5)   — per-row field class logits
      bbox_pred: (B, 32, 2)   — per-row (y_center, height) ∈ [0, 1]
    """
    def __init__(self,
                 cnn_channels: int = 512,
                 lstm_hidden:  int = 256,
                 gru_hidden:   int = 256,
                 lstm_layers:  int = 3,
                 gru_layers:   int = 3,
                 dropout:      float = 0.3):
        super().__init__()
        self.locator = SequenceLocator(
            input_size=cnn_channels,
            hidden_size=lstm_hidden,
            num_layers=lstm_layers,
            dropout=dropout,
        )
        self.classifier = FieldClassifier(
            input_size=2 * lstm_hidden,
            hidden_size=gru_hidden,
            num_layers=gru_layers,
            dropout=dropout,
        )

    def forward(self, feature_map: torch.Tensor):
        row_embed = self.locator(feature_map)    # (B, H, 2*lstm_hidden)
        logits, bbox = self.classifier(row_embed)
        return logits, bbox

    @torch.no_grad()
    def predict_fields(self, feature_map: torch.Tensor,
                       conf_threshold: float = 0.5) -> List[Dict[str, Any]]:
        """
        Inference helper: returns detected field regions as a list of dicts.
        Each dict: {'field': str, 'row_start': int, 'row_end': int, 'conf': float}
        (row indices are in the 32×32 feature grid, scale to original image later)
        """
        logits, bbox = self.forward(feature_map)  # (1, H, 5), (1, H, 2)
        probs = torch.softmax(logits[0], dim=-1)   # (H, 5)
        field_idx = FIELD_LABELS

        detections: List[Dict[str, Any]] = []
        H = probs.shape[0]
        current_field = None
        start_row = 0
        acc_conf = 0.0

        for row in range(H):
            conf, cls = probs[row].max(0)
            label = list(field_idx.keys())[cls.item()]
            conf  = conf.item()

            if label == 'other' or conf < conf_threshold:
                if current_field is not None:
                    detections.append({
                        'field': current_field,
                        'row_start': start_row,
                        'row_end': row - 1,
                        'conf': float(acc_conf) / max(int(row) - int(start_row), 1),
                    })
                    current_field = None
                    acc_conf = 0.0
            else:
                if current_field != label:
                    if current_field is not None:
                        detections.append({
                            'field': current_field,
                            'row_start': start_row,
                            'row_end': row - 1,
                            'conf': float(acc_conf) / max(int(row) - int(start_row), 1),
                        })
                    current_field = label
                    start_row = row
                    acc_conf = conf
                else:
                    acc_conf += conf  # type: ignore

        if current_field is not None:
            detections.append({
                'field': current_field,
                'row_start': start_row,
                'row_end': H - 1,
                'conf': float(acc_conf) / max(int(H) - int(start_row), 1),
            })

        return detections
