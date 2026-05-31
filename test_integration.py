#!/usr/bin/env python3
"""
Test script to verify enhanced_extractor integration with app.py
"""
import json
import os
import sys
from pathlib import Path

# Fix encoding for Arabic text output
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Import the enhanced extractor
from enhanced_extractor import extract_with_cache, save_verified_result

# Test 1: Check caching mechanism
print("=" * 80)
print("TEST 1: Testing Enhanced Extractor Caching")
print("=" * 80)

# Sample OCR text that might come from scan.py
sample_ocr_text = """
المريض: أحمد محمود فرج
رقم المريض: 0495644
التاريخ: 2024-01-15
الأدوية: Aspirin 100mg, Metoprolol 50mg
الختم: تم التوقيع بواسطة الطبيب
"""

# Test extraction with cache
result = extract_with_cache(sample_ocr_text, "test_medical_form.pdf")
print(f"\nExtraction result (type={type(result).__name__}):")
try:
    print(json.dumps(result, ensure_ascii=False, indent=2))
except:
    print(str(result))

# Test 2: Save and load verified result
print("\n" + "=" * 80)
print("TEST 2: Testing Verified Results Caching")
print("=" * 80)

verified_data = {
    "patient_name": "Ahmed Mahmoud Faraj",
    "patient_id": "0495644",
    "date": "2024-01-15",
    "insurance_id": "INS-2024-001",
    "provider": "Al-Salam Royal Hospital",
    "medications": "Aspirin 100mg, Metoprolol 50mg",
    "stamps": "Signed and stamped",
    "ocr_confidence": 0.95
}

# Save verified result
save_verified_result("test_medical_form.pdf", verified_data)
print("✅ Verified result saved")

# Check if file was created
verified_results_dir = Path("verified_results")
if verified_results_dir.exists():
    print(f"✅ Verified results directory exists at: {verified_results_dir.absolute()}")
    files = list(verified_results_dir.glob("*.json"))
    print(f"   Current verified result files: {len(files)}")
    if files:
        for f in files[:3]:  # Show first 3
            print(f"   - {f.name}")

# Test 3: Test with corrupted OCR (simulate what scan.py returns)
print("\n" + "=" * 80)
print("TEST 3: Testing Corrupted OCR Recovery")
print("=" * 80)

corrupted_ocr = "L HOSPITAL 0495644"
print(f"Input (corrupted): {corrupted_ocr}")

result = extract_with_cache(corrupted_ocr, "corrupted_test.pdf")
print(f"\nExtraction attempt result:")
try:
    print(json.dumps(result, ensure_ascii=False, indent=2))
except:
    print(str(result))

print("\n" + "=" * 80)
print("TESTS COMPLETE")
print("=" * 80)
