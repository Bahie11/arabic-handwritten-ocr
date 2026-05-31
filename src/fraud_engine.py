"""
fraud_engine.py
---------------
Local Fraud, Waste & Abuse (FWA) rules engine.

Codoxo-equivalent functionality:
  - Duplicate claim detection
  - Inflated prescription detection
  - ID / stamp field mismatch
  - Suspicious date patterns
  - Known high-risk provider flagging
  - Risk scoring (0-100) with alert levels

Works on extracted claim records (JSON dicts or list thereof).
"""

import re
import json
import os
from datetime import datetime
from collections import defaultdict
from typing import List, Dict, Any, Set, Optional

# ─────────────────────────────────────────────────────────────────────────────
# Constants / rule thresholds
# ─────────────────────────────────────────────────────────────────────────────
MAX_MEDS_NORMAL        = 4    # >4 meds per claim = abnormal
DUPLICATE_WINDOW_DAYS  = 30   # same patient + doc in same month = duplicate flag
HIGH_RISK_STAMPS: Set[str]  = {
    # Add known fraudulent provider names here
    "test_clinic", "fake hospital", "مستشفى وهمي",
}
KNOWN_VALID_ID_PREFIXES = {"05", "06", "07", "04"}   # Life Healthcare ID prefixes


# ─────────────────────────────────────────────────────────────────────────────
# Individual rule checkers
# ─────────────────────────────────────────────────────────────────────────────
def _check_missing_fields(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag records with no name, no ID, or no date."""
    flags = []
    if not record.get("patient_name", "").strip():
        flags.append({"rule": "MISSING_PATIENT_NAME",
                      "severity": "HIGH",
                      "detail": "Patient name field is empty"})
    if not record.get("patient_id", "").strip():
        flags.append({"rule": "MISSING_PATIENT_ID",
                      "severity": "HIGH",
                      "detail": "Patient ID field is empty"})
    if not record.get("date", "").strip():
        flags.append({"rule": "MISSING_DATE",
                      "severity": "MEDIUM",
                      "detail": "Claim date field is empty"})
    return flags


def _check_id_validity(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag IDs that don't match expected Life Healthcare format."""
    flags = []
    pid = re.sub(r'\D', '', record.get("patient_id", ""))
    if pid:
        if len(pid) < 6:
            flags.append({"rule": "SHORT_PATIENT_ID",
                          "severity": "MEDIUM",
                          "detail": f"ID '{pid}' is unusually short ({len(pid)} digits)"})
        prefix = pid[:2] if len(pid) >= 2 else ""  # type: ignore
        if prefix and prefix not in KNOWN_VALID_ID_PREFIXES:
            flags.append({"rule": "UNKNOWN_ID_PREFIX",
                          "severity": "LOW",
                          "detail": f"ID prefix '{prefix}' not in known Life Healthcare prefixes"})
    return flags


def _check_medication_count(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag excessive prescriptions."""
    flags = []
    meds_str = record.get("medications", "")
    if meds_str:
        count = len([m for m in meds_str.split(";") if m.strip()])
        if count > MAX_MEDS_NORMAL:
            flags.append({"rule": "EXCESS_MEDICATIONS",
                          "severity": "MEDIUM",
                          "detail": f"{count} medications prescribed (threshold: {MAX_MEDS_NORMAL})"})
    return flags


def _check_stamp_validity(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag missing stamps or known high-risk provider names."""
    flags = []
    stamp = record.get("stamps", "").strip().lower()
    if not stamp:
        flags.append({"rule": "MISSING_STAMP",
                      "severity": "HIGH",
                      "detail": "No clinic/doctor stamp detected"})
        return flags
    for hr in HIGH_RISK_STAMPS:
        if hr.lower() in stamp:
            flags.append({"rule": "HIGH_RISK_PROVIDER",
                          "severity": "CRITICAL",
                          "detail": f"Known high-risk provider matched: '{hr}'"})
    return flags


def _check_date_validity(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flag future dates or impossible date strings."""
    flags = []
    date_str = record.get("date", "").strip()
    if not date_str:
        return flags

    # Normalise
    date_str_norm = re.sub(r'[.\-]', '/', date_str)
    parsed = None
    for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y/%d/%m"):
        try:
            parsed = datetime.strptime(date_str_norm, fmt)
            break
        except ValueError:
            continue

    if parsed is None:
        flags.append({"rule": "INVALID_DATE_FORMAT",
                      "severity": "LOW",
                      "detail": f"Cannot parse date '{date_str}'"})
    else:
        now = datetime.now()
        if parsed > now:  # type: ignore
            flags.append({"rule": "FUTURE_DATE",
                          "severity": "HIGH",
                          "detail": f"Claim date '{date_str}' is in the future"})
        age_days = (now - parsed).days  # type: ignore
        if age_days > 365 * 3:
            flags.append({"rule": "STALE_CLAIM",
                          "severity": "MEDIUM",
                          "detail": f"Claim is {age_days} days old (>3 years)"})
    return flags


def _check_duplicates(records: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    Cross-record check: same patient_id + date within window = duplicate.
    Returns dict of filename → duplicate flags.
    """
    dup_flags: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen: Dict[str, List[str]] = defaultdict(list)  # key → [filenames]

    for rec in records:
        pid  = re.sub(r'\D', '', rec.get("patient_id", ""))
        date = rec.get("date", "").strip()
        fn   = rec.get("filename", "unknown")
        if pid and date:
            key = f"{pid}|{date}"
            if seen[key]:
                detail = f"Duplicate claim — same patient ID '{pid}' + date '{date}' as {seen[key]}"
                dup_flags[fn].append({"rule": "DUPLICATE_CLAIM",
                                      "severity": "CRITICAL",
                                      "detail": detail})
                for prev in seen[key]:
                    dup_flags[prev].append({"rule": "DUPLICATE_CLAIM",
                                            "severity": "CRITICAL",
                                            "detail": f"Duplicate also found in {fn}"})
            seen[key].append(fn)

    return dup_flags


def _check_tamper_score(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Use Danaya result embedded in record (if present) to flag tampering."""
    flags = []
    danaya = record.get("danaya", {})
    if not danaya:
        return flags
    tp = danaya.get("tamper_probability", 0.0)
    ag = danaya.get("ai_generated_probability", 0.0)
    if tp >= 0.75:
        flags.append({"rule": "IMAGE_TAMPERED_CRITICAL",
                      "severity": "CRITICAL",
                      "detail": f"Danaya: tamper probability = {tp:.0%}"})
    elif tp >= 0.40:
        flags.append({"rule": "IMAGE_TAMPERED_LIKELY",
                      "severity": "HIGH",
                      "detail": f"Danaya: tamper probability = {tp:.0%}"})
    if ag >= 0.50:
        flags.append({"rule": "AI_GENERATED_DOCUMENT",
                      "severity": "CRITICAL",
                      "detail": f"Danaya: AI-generated probability = {ag:.0%}"})
    return flags


# ─────────────────────────────────────────────────────────────────────────────
# Risk scorer
# ─────────────────────────────────────────────────────────────────────────────
_SEVERITY_WEIGHT = {"LOW": 5, "MEDIUM": 15, "HIGH": 30, "CRITICAL": 50}

def _score_flags(flags: List[Dict[str, Any]]) -> int:
    """Convert flags into a 0-100 risk score."""
    score = 0
    for f in flags:
        score += _SEVERITY_WEIGHT.get(f.get("severity", "LOW"), 5)
    return min(score, 100)


def _alert_level(score: int) -> str:
    if score >= 70:  return "CRITICAL"
    if score >= 45:  return "HIGH"
    if score >= 20:  return "MEDIUM"
    return "LOW"


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def analyse_record(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Run all single-record FWA rules on one extracted claim.
    Returns enriched record with 'fraud_analysis' key.
    """
    flags = []
    flags += _check_missing_fields(record)
    flags += _check_id_validity(record)
    flags += _check_medication_count(record)
    flags += _check_stamp_validity(record)
    flags += _check_date_validity(record)
    flags += _check_tamper_score(record)

    score = _score_flags(flags)
    level = _alert_level(score)

    return {
        **record,
        "fraud_analysis": {
            "risk_score":   score,
            "alert_level":  level,
            "flags":        flags,
            "flag_count":   len(flags),
            "engine":       "local_fwa_v1",
        }
    }


def analyse_batch(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Run all FWA rules (including cross-record duplicate check) on a list of claims.
    Returns enriched records with 'fraud_analysis' key.
    """
    # Single-record analysis first
    enriched = [analyse_record(r) for r in records]

    # Cross-record duplicates
    dup_flags = _check_duplicates(records)
    for rec in enriched:
        fn = rec.get("filename", "")
        if fn in dup_flags:
            rec["fraud_analysis"]["flags"].extend(dup_flags[fn])
            rec["fraud_analysis"]["flag_count"] = len(rec["fraud_analysis"]["flags"])
            rec["fraud_analysis"]["risk_score"]  = min(
                rec["fraud_analysis"]["risk_score"] + _score_flags(dup_flags[fn]), 100
            )
            rec["fraud_analysis"]["alert_level"] = _alert_level(
                rec["fraud_analysis"]["risk_score"]
            )

    return enriched


def print_summary(enriched: List[Dict[str, Any]]):
    """Print a coloured summary of FWA results to console."""
    print("\n" + "="*60)
    print("  FWA Fraud Analysis Summary")
    print("="*60)
    for rec in enriched:
        fa   = rec.get("fraud_analysis", {})
        name = rec.get("patient_name", "—")
        fn   = rec.get("filename", "—")
        lvl  = fa.get("alert_level", "?")
        score= fa.get("risk_score",  0)
        fcnt = fa.get("flag_count",  0)
        print(f"  {fn:20s} | {lvl:8s} | score={score:3d} | {fcnt} flags | {name}")
    print("="*60 + "\n")
