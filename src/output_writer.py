"""
output_writer.py
----------------
Writes extracted medical report data to structured output files.

Outputs:
  output/extracted_data.json  — primary structured output for text reading model
  output/extracted_data.csv   — tabular version
  output/extraction_log.txt   — human-readable summary log
"""

import json
import csv
import os
from datetime import datetime
from typing import Any, Optional, Dict, List


OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "output")

FIELD_ORDER = ["filename", "patient_name", "date", "patient_id", "stamps",
               "model_confidence", "processed_at"]


def _ensure_output_dir():
    os.makedirs(OUTPUT_DIR, exist_ok=True)


def format_record(filename: str, extracted: Dict[str, Any],
                  model_conf: float = 0.0) -> Dict[str, Any]:
    """
    Merges filename + extracted fields into a flat output record.

    Args:
        filename:   Source image filename
        extracted:  Dict returned by TextReaderModel.read_fields()
                    Keys: patient_name, date, patient_id, stamps
                    Each value: {text: str, confidence: float}
        model_conf: Overall CNN+RNN model confidence for this image.

    Returns:
        Flat record dict ready for JSON/CSV writing.
    """
    def _get(field):
        val = extracted.get(field, {})
        if isinstance(val, dict):
            return val.get('text', ''), val.get('confidence', 0.0)
        return str(val), 0.0

    name_text, name_conf    = _get('patient_name')
    date_text, date_conf    = _get('date')
    id_text,   id_conf      = _get('patient_id')
    stamp_text, stamp_conf  = _get('stamps')

    avg_ocr_conf = sum([name_conf, date_conf, id_conf, stamp_conf]) / 4.0

    return {
        "filename":         filename,
        "patient_name":     name_text,
        "date":             date_text,
        "patient_id":       id_text,
        "stamps":           stamp_text,
        "model_confidence": round(float(model_conf), 4),  # type: ignore
        "ocr_confidence":   round(float(avg_ocr_conf), 4),  # type: ignore
        "processed_at":     datetime.now().isoformat(timespec='seconds'),
        # Keep raw OCR confidences for downstream consumer
        "_details": {
            "patient_name_conf": name_conf,
            "date_conf":         date_conf,
            "patient_id_conf":   id_conf,
            "stamps_conf":       stamp_conf,
        }
    }


def write_json(records: List[Dict[str, Any]], path: Optional[str] = None) -> str:
    """
    Writes records to JSON file.
    Returns path of written file.
    """
    _ensure_output_dir()
    if path is None:
        path = os.path.join(OUTPUT_DIR, "extracted_data.json")
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(records, f, ensure_ascii=False, indent=2)
    print(f"[output] JSON written → {path}")
    return path


def write_csv(records: List[Dict[str, Any]], path: Optional[str] = None) -> str:
    """
    Writes flat fields to CSV (excludes _details nested dict).
    Returns path of written file.
    """
    _ensure_output_dir()
    if path is None:
        path = os.path.join(OUTPUT_DIR, "extracted_data.csv")

    flat_records = [{k: v for k, v in r.items() if k != '_details'}
                    for r in records]
    if not flat_records:
        return path

    fieldnames = list(flat_records[0].keys())
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(flat_records)
    print(f"[output] CSV  written → {path}")
    return path


def write_log(records: List[Dict[str, Any]], path: Optional[str] = None) -> str:
    """
    Writes a human-readable extraction log.
    """
    _ensure_output_dir()
    if path is None:
        path = os.path.join(OUTPUT_DIR, "extraction_log.txt")

    lines = [
        "=" * 70,
        "MEDICAL REPORT EXTRACTION LOG",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Total records: {len(records)}",
        "=" * 70, "",
    ]
    for r in records:
        lines += [
            f"File    : {r.get('filename', 'N/A')}",
            f"Name    : {r.get('patient_name', '')}",
            f"Date    : {r.get('date', '')}",
            f"ID      : {r.get('patient_id', '')}",
            f"Stamps  : {r.get('stamps', '')[:80]}",
            f"Conf.   : model={r.get('model_confidence', 0):.2%}  "
            f"ocr={r.get('ocr_confidence', 0):.2%}",
            "-" * 70,
        ]

    with open(path, 'w', encoding='utf-8') as f:
        f.write("\n".join(lines))
    print(f"[output] Log  written → {path}")
    return path


def write_all(records: List[Dict[str, Any]]) -> Dict[str, str]:
    """
    Convenience: writes JSON, CSV, and log in one call.
    Returns dict of {format: path}.
    """
    return {
        'json': write_json(records),
        'csv':  write_csv(records),
        'log':  write_log(records),
    }
