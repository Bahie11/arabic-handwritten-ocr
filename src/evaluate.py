"""
evaluate.py
-----------
Computes success rate metrics for the extraction pipeline.

Success is measured per-field:
  - patient_name : non-empty text was extracted
  - date         : a valid date pattern was found (YYYY-MM-DD or DD/MM/YYYY)
  - patient_id   : a digit sequence of >= 4 digits was found
  - stamps       : a clinic/hospital keyword was detected

Prints a detailed report and saves to output/success_report.json.
"""

import os
import re
import json
from datetime import datetime
from typing import Callable, Any, Optional, cast, Dict, List

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "output")

# Validation patterns ─────────────────────────────────────────────────────────
_DATE_RE = re.compile(
    r'(\d{4}[-/]\d{1,2}[-/]\d{1,2})'
    r'|(\d{1,2}[-/]\d{1,2}[-/]\d{4})'
    r'|(\d{2}[-/]\d{1,2}[-/]\d{2})'
    r'|(\d{4})'
)
_ID_RE     = re.compile(r'\d{4,}')
_ARABIC_RE = re.compile(r'[\u0600-\u06FF]')

def _norm(text: str) -> str:
    return text.translate(str.maketrans('\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669',
                                        '0123456789'))

_STAMP_KEYWORDS = {
    'clinic', 'hospital', 'medical', 'centre', 'center', 'dr',
    'apex', 'life', 'endocrinology', 'internal', 'medicine',
    'lic', 'care', 'health', 'laborator', 'royal', 'salam',
    'dental', 'alsalam', 'centet', 'accredited', 'primary',
    '\u0645\u0633\u062a\u0634\u0641', '\u0639\u064a\u0627\u062f',
    '\u0637\u0628', '\u0635\u062d\u064a', '\u0645\u0631\u0643\u0632',
    '\u0627\u0644\u0633\u0644\u0627\u0645', '\u0627\u0644\u0645\u0644\u0643\u064a',
    '\u062a\u0639\u0627\u0642\u062f',
}


def _valid_name(text: str) -> bool:
    if not text or len(text.strip()) < 3:
        return False
    has_latin  = any(c.isalpha() and ord(c) < 256 for c in text)
    has_arabic = bool(_ARABIC_RE.search(text))
    return has_latin or has_arabic


def _valid_date(text: str) -> bool:
    return bool(text and _DATE_RE.search(_norm(text)))


def _valid_id(text: str) -> bool:
    m = _ID_RE.search(_norm(text or ""))
    return bool(m and len(m.group()) >= 4)


def _valid_stamp(text: str) -> bool:
    if not text:
        return False
    lower = text.lower()
    kw_match = any(kw in lower for kw in _STAMP_KEYWORDS)
    arabic_chars = len(_ARABIC_RE.findall(text))
    return kw_match or arabic_chars >= 4


# ─────────────────────────────────────────────────────────────────────────────
# Core evaluation
# ─────────────────────────────────────────────────────────────────────────────
VALIDATORS: Dict[str, Callable[[str], bool]] = {
    'patient_name': _valid_name,
    'date':         _valid_date,
    'patient_id':   _valid_id,
    'stamps':       _valid_stamp,
}


def evaluate_records(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute field-level and overall success rates.

    Args:
        records: list of dicts from output_writer.format_record()

    Returns:
        Summary dict with per-field and overall success rates.
    """
    n = len(records)
    if n == 0:
        return {}

    counts: Dict[str, int] = {field: 0 for field in VALIDATORS}
    per_file: List[Dict[str, Any]] = []

    for rec in records:
        file_result: Dict[str, Any] = {'filename': rec.get('filename', ''), 'fields': cast(Dict[str, Any], {})}
        all_ok = True
        for field, validator in VALIDATORS.items():
            text = str(rec.get(field, ''))
            ok = validator(text)  # type: ignore
            counts[field] += int(ok)  # type: ignore
            file_result['fields'][field] = {'text': text[:80], 'ok': ok}  # type: ignore
            if not ok:
                all_ok = False
        file_result['all_fields_ok'] = all_ok
        per_file.append(file_result)

    overall_per_image = sum(1 for r in per_file if r['all_fields_ok'])

    summary = {
        'total_images': n,
        'evaluated_at': datetime.now().isoformat(timespec='seconds'),
        'field_success': {
            field: {
                'count':   counts[field],
                'total':   n,
                'rate':    round(float(counts[field] / n), 4),  # type: ignore
                'pct':     f"{float(counts[field] / n):.1%}",  # type: ignore
            }
            for field in VALIDATORS
        },
        'overall': {
            'all_fields_extracted': overall_per_image,
            'total': n,
            'rate':  round(float(overall_per_image / n), 4),  # type: ignore
            'pct':   f"{float(overall_per_image / n):.1%}",  # type: ignore
        },
        'per_file': per_file,
    }
    return summary


def print_success_report(summary: Dict[str, Any]):
    """Pretty-print the success report to console."""
    n = summary.get('total_images', 0)
    print()
    print("-" * 60)
    print("  EXTRACTION SUCCESS RATE REPORT")
    print(f"  Images evaluated : {n}")
    print(f"  Evaluated at     : {summary.get('evaluated_at', '')}")
    print("-" * 60)
    print(f"  {'Field':<20} {'Extracted':>10} {'Success Rate':>14}")
    print("  " + "-" * 48)
    for field, stats in summary.get('field_success', {}).items():
        bar_len = int(stats['rate'] * 20)
        bar = '=' * bar_len + '-' * (20 - bar_len)
        print(f"  {field:<20} {stats['count']:>4}/{stats['total']:<4}  "
              f"{stats['pct']:>7}  [{bar}]")
    print("  " + "-" * 48)
    overall = summary.get('overall', {})
    print(f"  {'ALL FIELDS':20} {overall.get('all_fields_extracted',0):>4}/{overall.get('total',0):<4}  "
          f"{overall.get('pct','0%'):>7}")
    print("-" * 60)


def save_report(summary: Dict[str, Any], path: Optional[str] = None) -> str:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if path is None:
        path = os.path.join(OUTPUT_DIR, "success_report.json")
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[evaluate] Success report saved -> {path}")
    return path


def run_evaluation(json_path: Optional[str] = None) -> Dict[str, Any]:
    """
    Load extracted_data.json and compute + print + save success summary.
    """
    if json_path is None:
        json_path = os.path.join(OUTPUT_DIR, "extracted_data.json")

    if not os.path.exists(json_path):
        print(f"[evaluate][ERROR] No data file found: {json_path}")
        return {}

    with open(json_path, 'r', encoding='utf-8') as f:
        records = json.load(f)

    print(f"\n[evaluate] Loaded {len(records)} records from {json_path}")
    summary = evaluate_records(records)
    print_success_report(summary)
    save_report(summary)
    return summary
