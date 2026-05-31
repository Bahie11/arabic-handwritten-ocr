# TrOCR Fast Mode Installation

TrOCR (Transformer-based OCR) provides 2-3x faster processing compared to EasyOCR, making it ideal for batch processing.

## Installation

### Option 1: Install TrOCR Dependencies (Recommended)

```bash
pip install transformers torch pillow
```

This adds ~2GB to your environment but enables the fast "TrOCR" mode in the Gradio UI.

### Option 2: Keep Only scan.py (Default)

If you don't install TrOCR, the app will automatically disable the "Fast" mode and only show "Accurate" mode (scan.py).

## Running the App

After installation:

```bash
python app.py
```

Then open: **http://localhost:7860**

## Performance Comparison

| Feature | scan.py (Accurate) | TrOCR (Fast) |
|---------|-------------------|-------------|
| Processing Time | 5-10s per image | 2-3s per image |
| Best For | Complex docs, poor quality | Clean documents, modern scans |
| Accuracy | Very High | High |
| Memory | ~1GB | ~2GB |
| Arabic Support | ✅ Yes | ✅ Yes |

## UI Features

Once running, you'll see:

- **Single Image Tab**: 
  - Upload button
  - **Processing Mode selector** (Accurate / Fast)
  - Extract button
  - Results display + JSON export

- **Batch Processing Tab**:
  - Multi-file upload
  - **Processing Mode selector** (Accurate / Fast)
  - Process button
  - Individual results for each image
  - Fraud detection + duplicate detection

## When to Use Each Mode

### Use "Accurate" (scan.py) When:
- Processing scanned/photocopied documents
- Documents have handwritten notes
- Image quality is poor
- Need maximum extraction accuracy

### Use "Fast" (TrOCR) When:
- Processing high-quality digital documents
- Complete batch is high-quality
- Processing time is critical
- Documents are clean and well-lit

## Testing TrOCR

To test if TrOCR is working:

```bash
python trocr_extractor.py
```

This will process `Reports/Real/wxxwd.jpeg` and output the results.

## Troubleshooting

### "TrOCR not installed" message
- Install: `pip install transformers torch`
- Restart the application

### Out of memory errors
- Reduce batch size
- Use "Accurate" mode instead
- Close other applications

### Slow performance on first run
- First model download takes ~5 minutes
- Subsequent runs are fast
- Models are cached in `~/.cache/huggingface/`

## Model Details

TrOCR uses the "microsoft/trocr-base-printed" model:
- Input: Images up to 384x384 pixels (automatically scaled)
- Output: UTF-8 text with Arabic support
- Language: Multilingual (Arabic, English, etc.)
- Size: ~160MB model file
