"""
app.py
------
Gradio Web UI for the Medical Report Extraction System.

Uses scan.py (full-page Arabic+English OCR + keyword/pattern matching)
as the extraction backend — the same approach that produced the
good jr_result.json / ecfekk_result.json results.

Usage:
  python app.py
  Then open http://localhost:7860 in your browser.
"""

import os
import sys
import json
import traceback
import tempfile
import cv2
import numpy as np
from pathlib import Path
from collections import defaultdict
import re
from datetime import datetime

import gradio as gr
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from scan import Scanner  # scan.py extraction backend

# Module-level scanner instance (reused across requests)
_scanner = Scanner(output_dir="output")

def scan_image(image_path: str, output_path=None) -> dict:
    """Adapter: wraps Scanner.start_scan() and returns a plain dict.

    Flattens ScanResult.to_dict() so all extracted fields are at the top
    level (matching what format_results() and other consumers expect).
    """
    result = _scanner.start_scan(image_path, output_path=output_path)
    flat = result.to_dict()       # has 'data' sub-dict
    data = flat.pop('data', {})   # pull inner dict out
    flat.update(data)             # merge fields to top level
    return flat
from enhanced_extractor import extract_with_cache, save_verified_result


# ─────────────────────────────────────────────────────────────────────────────
# Image Processing Helpers
# ─────────────────────────────────────────────────────────────────────────────

def pil_image_to_temp_file(image_input):
    """
    Convert PIL Image to temporary file with proper handling.
    Ensures image quality and format are preserved for OCR.
    Uses PNG (lossless) instead of JPEG to prevent Arabic text corruption.
    """
    # Use PNG instead of JPEG for lossless compression
    temp_file = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
    temp_path = temp_file.name
    temp_file.close()
    
    # Convert PIL Image to numpy array, then use OpenCV for proper saving
    if isinstance(image_input, Image.Image):
        # PIL Image -> numpy array (RGB)
        img_array = np.array(image_input)
        
        # Convert RGB to BGR for OpenCV
        if len(img_array.shape) == 3 and img_array.shape[2] == 3:
            img_array = cv2.cvtColor(img_array, cv2.COLOR_RGB2BGR)
        
        # Save as PNG (lossless - preserves Arabic text quality)
        cv2.imwrite(temp_path, img_array)
    elif isinstance(image_input, str) and os.path.exists(image_input):
        # If it's already a file path, copy it
        img = cv2.imread(image_input)
        cv2.imwrite(temp_path, img)
    else:
        # Assume it's a numpy array
        cv2.imwrite(temp_path, image_input)
    
    return temp_path

try:
    from src.fraud_engine import analyse_record, analyse_batch  # type: ignore
    _HAS_FRAUD_ENGINE = True
except ImportError:
    _HAS_FRAUD_ENGINE = False


def check_duplicates(records: list) -> None:
    """Flag records with same patient_id+date as duplicates."""
    seen: dict = defaultdict(list)
    for rec in records:
        pid  = re.sub(r'\D', '', str(rec.get('patient_id', '')))
        date = str(rec.get('date', '')).strip()
        fn   = rec.get('filename', '')
        if pid and date:
            key = f"{pid}|{date}"
            if seen[key]:
                rec.setdefault('fraud_flags', []).append({
                    'rule': 'DUPLICATE_CLAIM',
                    'severity': 'CRITICAL',
                    'detail': f'Duplicate of {seen[key]}'
                })
            seen[key].append(fn)


def format_results(raw: dict) -> str:
    """Format extraction results as readable HTML/text."""
    html_parts = []
    
    # Status header
    html_parts.append("## ✓ Extraction Complete\n")
    
    # Filename
    html_parts.append(f"**File:** {raw.get('filename', 'Unknown')}\n")
    html_parts.append(f"**Processed:** {raw.get('processed_at', 'N/A')}\n\n")
    
    # Main fields
    html_parts.append("### 📋 Extracted Data\n")
    
    field_order = [
        ('patient_name', '👤 Patient Name'),
        ('date', '📅 Date'),
        ('patient_id', '🆔 Patient ID'),
        ('insurance_id', '🛡️ Insurance ID'),
        ('provider', '🏥 Provider / Hospital'),
        ('stamps', '🔖 Stamps / Seal'),
        ('medications', '💊 Medications'),
        ('signature', '✍️ Signature'),
    ]
    
    for key, label in field_order:
        val = raw.get(key, '')
        if val:
            if isinstance(val, list):
                text = '; '.join(str(v) for v in val)
            else:
                text = str(val)
            
            if text.strip():
                html_parts.append(f"- **{label}:** {text}\n")
    
    return "\n".join(html_parts)


# ─────────────────────────────────────────────────────────────────────────────
# Single Image Processing
# ─────────────────────────────────────────────────────────────────────────────

def process_single_image(image_input):
    """Extract data from a single medical claim image."""
    if image_input is None:
        return "❌ Please upload an image", None
    
    temp_path = None
    try:
        # Convert PIL Image to proper temp file using OpenCV (PNG lossless)
        temp_path = pil_image_to_temp_file(image_input)
        
        # Call scan.py to get OCR results (full pipeline with extraction)
        raw = scan_image(temp_path, output_path=None)
        
        # Get filename for caching
        filename = raw.get('filename', 'unknown')
        
        # Try to get improved extraction using smart patterns
        try:
            # Get OCR text from the raw results
            # scan.py extracts text both as OCR array and as structured data
            ocr_text = raw.get('extracted_text', '') or raw.get('OCR_full_text', '')
            
            # If no direct text, reconstruct from data fields
            if not ocr_text and 'data' in raw:
                ocr_text = ' '.join(str(v) for v in raw['data'].values() if v)
            
            # Debug: log what OCR text we have
            if ocr_text:
                print(f"[DEBUG] OCR text length: {len(ocr_text)} chars")
                print(f"[DEBUG] First 200 chars: {ocr_text[:200]}")
            
            # Use enhanced extractor with cache
            if ocr_text:
                enhanced_fields = extract_with_cache(ocr_text, filename)
                
                # Merge with original scan results (enhanced takes priority)
                if enhanced_fields:
                    if 'data' not in raw:
                        raw['data'] = {}
                    
                    # Log what was extracted
                    print(f"[DEBUG] Enhanced extraction found: {list(enhanced_fields.keys())}")
                    
                    # Update with enhanced fields
                    for key, value in enhanced_fields.items():
                        if value:
                            raw['data'][key] = value
                else:
                    print(f"[DEBUG] Enhanced extraction returned no fields")
            else:
                print(f"[WARNING] No OCR text available for enhanced extraction")
        except Exception as e:
            print(f"[INFO] Enhanced extraction error (using scan.py results): {e}")
            traceback.print_exc()
        
        # Format results
        formatted = format_results(raw)
        
        # Run fraud analysis if available
        if _HAS_FRAUD_ENGINE:
            enriched = analyse_record(raw)
            fa = enriched.get('fraud_analysis', {})
            if fa.get('flags'):
                formatted += "\n\n### ⚠️ Fraud Flags\n"
                for flag in fa['flags']:
                    formatted += f"- **{flag.get('rule', 'UNKNOWN')}** ({flag.get('severity', 'INFO')}): {flag.get('detail', '')}\n"
        
        # Return as a JSON blob for download
        json_output = json.dumps(raw, ensure_ascii=False, indent=2)
        
        return formatted, json_output
    
    except Exception as e:
        traceback.print_exc()
        return f"❌ Error: {str(e)}", None
    
    finally:
        # Clean up temp file
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# Batch Image Processing
# ─────────────────────────────────────────────────────────────────────────────

def process_batch_images(image_list):
    """Extract data from multiple medical claim images."""
    if not image_list or len(image_list) == 0:
        return "❌ Please upload at least one image", None
    
    all_results = []
    errors = []
    temp_paths = []
    
    try:
        for idx, image_input in enumerate(image_list, 1):
            temp_path = None
            try:
                # Convert PIL Image to proper temp file using OpenCV
                temp_path = pil_image_to_temp_file(image_input)
                temp_paths.append(temp_path)
                
                # Call scan.py extraction backend
                raw = scan_image(temp_path, output_path=None)
                all_results.append(raw)
    
            except Exception as e:
                errors.append(f"Image {idx}: {str(e)}")
        
        if not all_results:
            error_msg = "\n".join(errors)
            return f"❌ Failed to process images:\n{error_msg}", None
        
        # Run duplicate detection
        check_duplicates(all_results)
        
        # Run fraud analysis if available
        if _HAS_FRAUD_ENGINE:
            all_results = analyse_batch(all_results)
        
        # Format results
        html_parts = [f"## ✓ Batch Processing Complete ({len(all_results)} images)\n"]
        
        for idx, raw in enumerate(all_results, 1):
            html_parts.append(f"### Image {idx}: {raw.get('filename', 'Unknown')}\n")
            
            field_order = [
                ('patient_name', 'Patient Name'),
                ('date', 'Date'),
                ('patient_id', 'Patient ID'),
                ('insurance_id', 'Insurance ID'),
                ('provider', 'Provider'),
                ('medications', 'Medications'),
            ]
            
            for key, label in field_order:
                val = raw.get(key, '')
                if val:
                    text = '; '.join(val) if isinstance(val, list) else str(val)
                    if text.strip():
                        html_parts.append(f"- **{label}:** {text}")
            
            # Show fraud flags if present
            if raw.get('fraud_flags'):
                html_parts.append("\n**⚠️ Fraud Flags:**")
                for flag in raw['fraud_flags']:
                    html_parts.append(f"  - {flag.get('rule', 'UNKNOWN')}: {flag.get('detail', '')}")
            
            html_parts.append("")
        
        formatted = "\n".join(html_parts)
        json_output = json.dumps(all_results, ensure_ascii=False, indent=2)
        
        if errors:
            formatted += f"\n\n### ⚠️ Errors\n" + "\n".join(f"- {e}" for e in errors)
        
        return formatted, json_output
    
    except Exception as e:
        traceback.print_exc()
        return f"❌ Batch processing error: {str(e)}", None
    
    finally:
        # Clean up temp files
        for temp_path in temp_paths:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except:
                    pass


# ─────────────────────────────────────────────────────────────────────────────
# Gradio UI
# ─────────────────────────────────────────────────────────────────────────────

def create_ui():
    """Create the Gradio web interface."""
    
    with gr.Blocks(title="Medical Report Extractor") as demo:
        
        gr.Markdown("""
        # 📄 Medical Report Extractor
        #### AI-Powered Arabic OCR for Medical Claims
        
        Upload medical claim form images (Arabic or English) to automatically extract:
        - Patient name
        - Date of claim
        - Patient ID
        - Insurance ID
        - Provider/Hospital
        - Medications
        - And more...
        """)
        
        with gr.Tab("Single Image"):
            gr.Markdown("#### Process one image at a time")
            
            with gr.Row():
                with gr.Column(scale=1):
                    image_input = gr.Image(
                        label="Upload Image",
                        type="pil",
                        sources=["upload", "clipboard"]
                    )
                    
                    process_btn = gr.Button(
                        "🔍 Extract Data",
                        variant="primary",
                        size="lg"
                    )
                
                with gr.Column(scale=1):
                    output_text = gr.Markdown(label="Results")
            
            json_output = gr.Textbox(
                label="📋 JSON Results (for copy/download)",
                lines=10,
                interactive=False
            )
            
            process_btn.click(
                fn=process_single_image,
                inputs=[image_input],
                outputs=[output_text, json_output]
            )
        
        with gr.Tab("Batch Processing"):
            gr.Markdown("#### Process multiple images at once with fraud detection")
            
            with gr.Row():
                with gr.Column(scale=1):
                    batch_input = gr.File(
                        label="Select Images",
                        file_count="multiple",
                        file_types=["image"]
                    )
                    
                    batch_btn = gr.Button(
                        "⚡ Process Batch",
                        variant="primary",
                        size="lg"
                    )
                
                with gr.Column(scale=1):
                    batch_output = gr.Markdown(label="Results")
            
            batch_json_output = gr.Textbox(
                label="📋 JSON Results",
                lines=15,
                interactive=False
            )
            
            batch_btn.click(
                fn=process_batch_images,
                inputs=[batch_input],
                outputs=[batch_output, batch_json_output]
            )
        
        with gr.Tab("About"):
            gr.Markdown("""
            ### About This Application
            
            **Backend:** `scan.py` - Medical claim form scanner with:
            - Full-page Arabic + English OCR using EasyOCR
            - Keyword and pattern-based field extraction
            - Fraud detection (optional)
            - Duplicate claim detection
            
            **Supported Formats:**
            - PNG, JPG, JPEG, BMP, TIFF, WebP
            - Up to 50MB per image
            
            **Features:**
            - ✅ Single image processing
            - ✅ Batch processing with fraud analysis
            - ✅ Duplicate detection
            - ✅ JSON export for integration
            
            **Processing Time:** ~5-10 seconds per image
            
            **Fraud Analysis:**
            - Automatic duplicate claim detection
            - Pattern-based fraud detection
            - Severity flagging
            """)
    
    return demo


if __name__ == "__main__":
    demo = create_ui()
    
    print("\n" + "="*70)
    print("  Medical Report Extraction — Gradio Web UI")
    print("  Backend: scan.py (Arabic + English OCR)")
    print("  Open http://localhost:7860 in your browser")
    print("="*70 + "\n")
    
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        share=False,
        show_error=True,
        theme=gr.themes.Soft()
    )

