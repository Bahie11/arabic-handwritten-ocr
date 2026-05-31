#!/usr/bin/env python3
"""
Full integration test simulating app.py flow
"""
import json
import os
from pathlib import Path
from PIL import Image
import numpy as np

print("Testing full app.py integration flow...")
print("=" * 80)

# Check if we can import all required modules
try:
    from app import process_single_image
    print("✅ app.py imports successfully")
except Exception as e:
    print(f"❌ Error importing app.py: {e}")
    exit(1)

# Create a simple test image (white/blank medical form)
print("\nCreating test image...")
test_image = Image.new('RGB', (800, 600), color='white')

# Add some test text to the image (simulate medical form)
from PIL import ImageDraw
draw = ImageDraw.Draw(test_image)
draw.text((50, 50), "TEST MEDICAL FORM", fill='black')
draw.text((50, 100), "Patient ID: 0495644", fill='black')
draw.text((50, 150), "Date: 2024-01-15", fill='black')

print("✅ Test image created")

# Test processing
print("\nTesting process_single_image()...")
try:
    formatted_output, json_output = process_single_image(test_image)
    
    print("✅ process_single_image() executed successfully")
    print(f"\nFormatted output preview:\n{formatted_output[:200]}...")
    
    if json_output:
        data = json.loads(json_output)
        print(f"\n✅ JSON output is valid")
        print(f"   Keys in output: {list(data.keys())}")
        if 'data' in data:
            print(f"   Keys in data: {list(data['data'].keys())}")
    else:
        print("❌ JSON output is empty")
        
except Exception as e:
    print(f"❌ Error in process_single_image(): {e}")
    import traceback
    traceback.print_exc()

print("\n" + "=" * 80)
print("INTEGRATION TEST COMPLETE")
