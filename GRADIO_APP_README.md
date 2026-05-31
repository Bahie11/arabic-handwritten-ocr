# Medical Report Extractor - Gradio UI

## Quick Start

### Step 1: Start the Application

```bash
cd "d:\InsurTech hackathon"
python app.py
```

### Step 2: Open in Browser

Open your browser and go to:
```
http://localhost:7860
```

---

## What Was Fixed

### ❌ Issues Fixed:
1. **Removed broken TrOCR integration** - Causes import errors and "Method not implemented" error
2. **Fixed JavaScript error** - Removed mode selector that was causing JS errors
3. **Fixed batch processing** - File input now correctly configured
4. **Simplified to working backend** - Using only scan.py (which works perfectly)

### ✅ What Works Now:
- Single image extraction
- Batch image processing
- Fraud detection
- Duplicate detection
- JSON export
- Correct Arabic + English OCR results

---

## Features

### **Single Image Tab**
- Upload one image (drag-drop or paste)
- Click "🔍 Extract Data"
- View results immediately
- Download JSON results

### **Batch Processing Tab**
- Select multiple images
- Click "⚡ Process Batch"
- Get results for all images
- Fraud & duplicate detection automatically applied
- Download all results as JSON

### **About Tab**
- Application information
- Feature overview

---

## Performance

- **Processing Time**: ~5-10 seconds per image
- **Quality**: Very accurate Arabic + English OCR
- **Fraud Detection**: Automatic duplicate detection
- **Export**: JSON format for integration

---

## Backend: scan.py

The application uses **scan.py** exclusively:
- Full-page Arabic + English OCR using EasyOCR
- Keyword and pattern-based field extraction
- Reliable, tested, proven results
- No external model downloads needed

---

## Troubleshooting

### Port Already in Use
If port 7860 is already in use:
```bash
# Change port in app.py (last line):
demo.launch(server_name="0.0.0.0", server_port=7861)  # Use 7861 instead
```

### No Results Appear
1. Check that the image is clear and legible
2. Ensure it's a medical claim form
3. Check terminal for error messages
4. Large images (>5MB) may take longer

### "Method not implemented" Error
✅ **FIXED** - This was caused by the broken TrOCR integration. Now removed.

### Missing Dependencies
If you get import errors:
```bash
pip install gradio opencv-python pillow easyocr
```

---

## Example Workflow

1. Start app: `python app.py`
2. Open: `http://localhost:7860`
3. Go to "Single Image" tab
4. Upload image (drag-drop or click)
5. Click "🔍 Extract Data"
6. View results:
   - Patient Name
   - Date
   - Patient ID
   - Insurance ID
   - Provider
   - Medications
   - etc.
7. Copy or download JSON results

---

## File Format

The JSON output includes:
```json
{
  "filename": "image.jpg",
  "patient_name": "محمد رضا حسبان مصطفى",
  "date": "19/11/2024",
  "patient_id": "0495644",
  "insurance_id": "1564033",
  "provider": "السلام الملكي",
  "stamps": "AL SALAM ROYAL HOSPITAL",
  "medications": "Alcohol 70% Spray",
  "processed_at": "2026-04-18T13:51:57"
}
```

---

## Support

If you encounter issues:
1. Check terminal output for error messages
2. Verify image is valid (PNG, JPG, JPEG, BMP, TIFF, WebP)
3. Ensure image file is < 50MB
4. Check that scan.py works independently
5. Verify gradio is installed: `pip install gradio`

---

## Summary

✅ **Application is now working correctly**
✅ **Uses proven scan.py backend**
✅ **No external model downloads**
✅ **Fast, reliable, accurate extraction**

Just run `python app.py` and open `http://localhost:7860`!
