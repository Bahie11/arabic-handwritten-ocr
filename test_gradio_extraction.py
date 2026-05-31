"""
Quick test to verify Gradio extraction matches scan.py results.
"""

import os
import json
from PIL import Image
from app import process_single_image

# Test with the wxxwd.jpeg file
test_image_path = r"Reports\Real\wxxwd.jpeg"

if os.path.exists(test_image_path):
    print(f"Testing with: {test_image_path}\n")
    
    # Load image as PIL
    img = Image.open(test_image_path)
    
    # Process through Gradio
    result_text, json_str = process_single_image(img)
    
    print("=" * 70)
    print("GRADIO RESULT:")
    print("=" * 70)
    print(result_text)
    print("\n")
    print("=" * 70)
    print("JSON OUTPUT:")
    print("=" * 70)
    print(json_str)
    
    # Parse and display raw data
    if json_str:
        raw = json.loads(json_str)
        print("\n" + "=" * 70)
        print("EXTRACTED FIELDS:")
        print("=" * 70)
        for key, value in raw.items():
            if key not in ['filename', 'scan_type', 'status', 'error', 'processed_at']:
                print(f"  {key}: {value}")
else:
    print(f"Test image not found: {test_image_path}")
