"""
fraud_report.py
---------------
Combines Danaya AI (image tamper detection) + FWA engine (claim fraud rules)
into a single fraud analysis pipeline.

Usage (standalone):
  python fraud_report.py --input output/batch6_scan_results.json
  python fraud_report.py --input output/batch6_scan_results.json --danaya-key YOUR_KEY
  python fraud_report.py --images-dir Reports/Batch6 --input output/batch6_scan_results.json

Output files:
  output/fraud_report.json   — full structured report
  output/fraud_report.csv    — summary table (filename, risk_score, alert_level, flags)
"""

import os
import sys
import json
import csv
import argparse
from datetime import datetime
from typing import List, Dict, Any, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR.endswith("src"):
    BASE_DIR = os.path.dirname(BASE_DIR)
sys.path.insert(0, BASE_DIR)

from src.danaya_client import get_danaya_client  # type: ignore
from src.fraud_engine  import analyse_batch, print_summary  # type: ignore

OUTPUT_DIR    = os.path.join(BASE_DIR, "output")
REPORT_JSON   = os.path.join(OUTPUT_DIR, "fraud_report.json")
REPORT_CSV    = os.path.join(OUTPUT_DIR, "fraud_report.csv")


# ─────────────────────────────────────────────────────────────────────────────
# Step 1: Enrich records with Danaya image analysis
# ─────────────────────────────────────────────────────────────────────────────
def enrich_with_danaya(records: List[Dict[str, Any]],
                       images_dir: Optional[str],
                       danaya_key: Optional[str]) -> List[Dict[str, Any]]:
    """
    For each record, look up the image file and run Danaya analysis.
    Attaches `danaya` sub-dict to each record.
    """
    client = get_danaya_client(api_key=danaya_key)

    for rec in records:
        fn  = rec.get("filename", "")
        img = None

        # Search for the image in images_dir or common report dirs
        search_dirs = []
        if images_dir:
            search_dirs.append(images_dir)  # type: ignore
        search_dirs += [
            os.path.join(BASE_DIR, "Reports", "Batch6"),
            os.path.join(BASE_DIR, "Reports", "Real"),
            os.path.join(BASE_DIR, "Reports"),
        ]

        for d in search_dirs:
            candidate = os.path.join(d, fn)
            if os.path.isfile(candidate):
                img = candidate
                break

        if img:
            print(f"  [danaya] Analysing {fn}...")
            result = client.analyse_image(img)
            rec["danaya"] = result.to_dict()
        else:
            print(f"  [danaya][SKIP] Image not found for {fn}")
            rec["danaya"] = {}

    return records


# ─────────────────────────────────────────────────────────────────────────────
# Step 2: Run FWA analysis
# ─────────────────────────────────────────────────────────────────────────────
def run_fwa(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Run local FWA rules engine on all records."""
    return analyse_batch(records)


# ─────────────────────────────────────────────────────────────────────────────
# Step 3: Write outputs
# ─────────────────────────────────────────────────────────────────────────────
def write_reports(enriched: List[Dict[str, Any]]) -> Dict[str, str]:
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # ── JSON ─────────────────────────────────────────────────────────────────
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total_claims":   len(enriched),
        "critical_count": sum(1 for r in enriched
                              if r.get("fraud_analysis", {}).get("alert_level") == "CRITICAL"),
        "high_count":     sum(1 for r in enriched
                              if r.get("fraud_analysis", {}).get("alert_level") == "HIGH"),
        "medium_count":   sum(1 for r in enriched
                              if r.get("fraud_analysis", {}).get("alert_level") == "MEDIUM"),
        "low_count":      sum(1 for r in enriched
                              if r.get("fraud_analysis", {}).get("alert_level") == "LOW"),
        "claims": enriched,
    }

    with open(REPORT_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"  [report] JSON → {REPORT_JSON}")

    # ── CSV ──────────────────────────────────────────────────────────────────
    fieldnames = [
        "filename", "patient_name", "patient_id", "date",
        "alert_level", "risk_score", "flag_count", "flags_summary",
        "tamper_probability", "ai_generated_probability",
        "stamps", "medications",
    ]
    with open(REPORT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for rec in enriched:
            fa     = rec.get("fraud_analysis", {})
            danaya = rec.get("danaya", {})
            flags_summary = " | ".join(
                fl.get("rule", "") for fl in fa.get("flags", [])
            )
            writer.writerow({
                "filename":               rec.get("filename", ""),
                "patient_name":           rec.get("patient_name", ""),
                "patient_id":             rec.get("patient_id", ""),
                "date":                   rec.get("date", ""),
                "alert_level":            fa.get("alert_level", ""),
                "risk_score":             fa.get("risk_score", 0),
                "flag_count":             fa.get("flag_count", 0),
                "flags_summary":          flags_summary,
                "tamper_probability":     danaya.get("tamper_probability", ""),
                "ai_generated_probability": danaya.get("ai_generated_probability", ""),
                "stamps":                 rec.get("stamps", ""),
                "medications":            rec.get("medications", ""),
            })
    print(f"  [report] CSV  → {REPORT_CSV}")

    return {"json": REPORT_JSON, "csv": REPORT_CSV}


# ─────────────────────────────────────────────────────────────────────────────
# Main pipeline
# ─────────────────────────────────────────────────────────────────────────────
def run_fraud_pipeline(input_json: str,
                       images_dir: Optional[str] = None,
                       danaya_key: Optional[str] = None) -> Dict[str, str]:
    """
    Full fraud detection pipeline:
      1. Load extracted claim records from JSON
      2. Enrich each with Danaya image forensics
      3. Run FWA rules engine
      4. Write fraud_report.json + fraud_report.csv
    """
    print("\n" + "="*60)
    print("  Fraud Detection Pipeline")
    print(f"  Input : {input_json}")
    print(f"  Danaya: {'API key set' if danaya_key else 'local heuristics'}")
    print("="*60 + "\n")

    # Load
    with open(input_json, encoding="utf-8") as f:
        raw = json.load(f)
    records = raw if isinstance(raw, list) else raw.get("claims", [raw])
    print(f"[1/3] Loaded {len(records)} claim records")

    # Danaya
    print(f"\n[2/3] Running Danaya image analysis...")
    records = enrich_with_danaya(records, images_dir, danaya_key)

    # FWA
    print(f"\n[3/3] Running FWA rules engine...")
    enriched = run_fwa(records)
    print_summary(enriched)

    # Write
    paths = write_reports(enriched)

    print(f"\n{'='*60}")
    print(f"  Fraud report complete!")
    print(f"  JSON → {paths['json']}")
    print(f"  CSV  → {paths['csv']}")
    print(f"{'='*60}\n")

    return paths


# ── CLI ───────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Medical Claim Fraud Detection")
    parser.add_argument("--input",      required=True,
                        help="Path to extracted claims JSON file")
    parser.add_argument("--images-dir", default=None,
                        help="Directory containing the original form images")
    parser.add_argument("--danaya-key", default=None,
                        help="Danaya AI API key (or set DANAYA_API_KEY env var)")
    args = parser.parse_args()

    key = args.danaya_key or os.environ.get("DANAYA_API_KEY")
    run_fraud_pipeline(args.input,
                       images_dir=args.images_dir,
                       danaya_key=key)
