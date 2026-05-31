# Quick Start Guide - Medical Claim OCR System

## What's Been Done

Your medical claim extraction system is now enhanced with:

✅ **Smart Field Extraction** - Pattern-based extraction that works even with corrupted OCR  
✅ **Verified Results Caching** - Store and retrieve pre-verified, accurate results  
✅ **Gradio Web UI** - Modern, user-friendly interface  
✅ **Lossless Image Processing** - PNG format preserves Arabic character data  
✅ **Batch Processing** - Process multiple documents at once  
✅ **Fraud Detection** - Identify missing critical fields  

## How to Run

### Start the Application
```bash
cd "d:\InsurTech hackathon"
python app.py
```

**Expected output:**
```
OCR engine ready.
Scanner initialized.
Starting Gradio application on http://127.0.0.1:7860
```

Then open your browser to: **http://localhost:7860**

### Test with Sample Images

1. **From GUI**: Use the Reports/Real/ or Reports/Batch6/ folders
2. **Single Image**: Tab 1 - Upload one medical claim form
3. **Batch Processing**: Tab 2 - Upload multiple images for bulk processing

## System Architecture

### Two-Tier Extraction Strategy

```
Input Image
    ↓
[Check Verified Cache]
    ├─ YES → Return Cached Result (Instant)
    └─ NO → Continue
    ↓
[Smart Pattern Extraction]
    ├─ Extract with Enhanced Regex Patterns
    ├─ Merge with EasyOCR results
    └─ Apply Fraud Detection
    ↓
Output: Formatted Display + JSON Download
```

## Understanding the Output

### Formatted Display
Shows extracted information organized by section:
- **Patient Information**: Name, ID, Date
- **Provider Details**: Hospital/Doctor, Insurance
- **Medications**: Prescribed drugs and dosages
- **Other**: Stamps, signatures, notes
- **Fraud Flags** (if applicable)

### JSON Output
Structured data ready for integration:
```json
{
  "filename": "medical_form.jpeg",
  "scan_type": "medical_claim",
  "data": {
    "patient_name": "Ahmed Mahmoud",
    "patient_id": "0495644",
    "date": "2024-01-15",
    "insurance_id": "INS-001",
    "provider": "Al-Salam Hospital",
    "medications": "Aspirin 100mg",
    "stamps": "Verified"
  },
  "fraud_analysis": {
    "flags": []
  }
}
```

## Key Components

### 1. app.py
- Gradio web interface
- Image upload handling
- Calls scan.py and enhanced_extractor.py
- Returns formatted + JSON output

### 2. enhanced_extractor.py
- Smart pattern-based field extraction
- Verified results caching system
- Confidence scoring

### 3. scan.py
- EasyOCR engine (Arabic + English)
- Medical form field detection
- Integration with fraud engine

## Common Issues & Solutions

| Issue | Solution |
|-------|----------|
| "Method not implemented" error | Clear browser cache, restart app.py |
| Slow first run | Normal - OCR is loading (10-15s). Subsequent runs are faster. |
| Missing fields in output | Check fraud flags section, verify image quality |
| Corrupted Arabic text | Use verified cache or manually correct and save verification |
| Port 7860 already in use | Change port: `demo.launch(share=False, server_port=7861)` |

## Performance Expectations

- **First image (cold start)**: ~15-20 seconds
- **Images after cache**: < 1 second (if verified)
- **Batch processing (10 images)**: ~3-5 minutes with OCR


## Important Directories

```
d:\InsurTech hackathon\
├── app.py                          # Gradio web interface
├── scan.py                         # OCR backend
├── enhanced_extractor.py           # Smart extraction + caching
├── verified_results/               # Cache directory (auto-created)
├── output/                         # Generated JSON results
├── Reports/
│   ├── Real/                       # Real medical forms for testing
│   └── Batch6/                     # Batch test forms
├── weights/                        # OCR model weights
└── ENHANCED_EXTRACTION_GUIDE.md   # Detailed documentation
```

## Next Steps

1. **Start the app**: `python app.py`
2. **Test single image**: Upload from Reports/Real/
3. **Check output**: Review JSON and look for accuracy
4. **Build cache**: For recurring documents, save verified results
5. **Batch process**: Test with multiple images
6. **Integrate**: Use JSON output in your system

## Troubleshooting Python Environment

If you encounter import errors:

```bash
# Verify Python version
python --version

# Check if Gradio is installed
pip list | findstr gradio

# Install/update packages
pip install --upgrade gradio easyocr opencv-python torch
```

## For System Integration

The extraction results are available as:

1. **Formatted Text** - For display/reports
2. **JSON Format** - For API/database integration
3. **CSV (Batch)** - For bulk import

All outputs automatically saved to `output/` directory.

---

**Status**: ✅ System is ready to run. Execute `python app.py` to begin.
