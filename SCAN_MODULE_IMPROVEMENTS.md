# scan.py - Backend Scanning Engine Improvements

## Overview
`scan.py` has been refactored from a simple CLI script into a **production-ready backend scanning engine** designed to be the primary interface between a GUI application and OCR/extraction logic.

---

## Key Improvements

### 1. **Architecture & Design**

#### Before:
- Simple sequential functions
- Global OCR reader singleton without thread safety
- Limited error handling
- Monolithic logic mixing OCR, extraction, and I/O

#### After:
- **Clean class hierarchy**:
  - `OCREngine`: Thread-safe singleton for OCR operations
  - `FieldExtractor`: Stateless field extraction with reusable methods
  - `Scanner`: Main backend interface with clear lifecycle management
  - `ScanResult`: Dataclass for structured results

- **Separation of concerns**: Each class has a single responsibility
- **Thread-safe singleton**: OCREngine uses `threading.Lock()` for safety
- **Extensible design**: Easy to add new scan types via `ScanType` enum

### 2. **Public API (Scanner Class)**

Clean, GUI-friendly methods:

```python
scanner = Scanner(output_dir="output")

# Start a scan
result = scanner.start_scan("path/to/image.jpg")

# Check status
status = scanner.get_status()  # Returns ScanStatus enum

# Get current result
result = scanner.get_results()  # Returns ScanResult or None

# Stop scanning (for async operations)
scanner.stop_scan()

# Reset state
scanner.reset()
```

### 3. **Structured Result Format (ScanResult)**

Consistent, JSON-serializable output:

```python
@dataclass
class ScanResult:
    filename: str
    scan_type: str
    status: str  # "success" or "error"
    data: Dict[str, Any]  # Extracted fields
    error: Optional[str]  # Error message if failed
    processed_at: str  # ISO timestamp
    
    # Methods:
    def to_dict() -> Dict  # Return as dictionary
    def to_json() -> str   # Return as JSON string
```

Example output:

```json
{
  "filename": "jr.jpeg",
  "scan_type": "medical_claim",
  "status": "success",
  "data": {
    "filename": "jr.jpeg",
    "patient_name": "أحمد محمد",
    "date": "2024/01/15",
    "patient_id": "0451234",
    "insurance_id": "12345678",
    "provider": "مستشفى السلام",
    "stamps": "الدكتور علي محمود",
    "medications": "Tablet 500mg; Spray x2"
  },
  "error": null,
  "processed_at": "2024-01-15T14:23:45"
}
```

### 4. **Comprehensive Error Handling**

```python
try:
    result = scanner.start_scan(image_path)
except FileNotFoundError as e:
    # Handle missing file
except ValueError as e:
    # Handle invalid scan type
except Exception as e:
    # Handle OCR or processing errors
    # Error is also stored in result.error
```

All errors are:
- ✅ Logged with context
- ✅ Stored in ScanResult for retrieval
- ✅ Raised for client handling
- ✅ Include stack traces when needed

### 5. **Professional Logging**

Structured logging using Python's `logging` module:

```
2024-01-15 14:23:45,123 - scan.Scanner - INFO - Scanner initialized. Output directory: output
2024-01-15 14:23:46,456 - scan.Scanner - INFO - Starting scan: reports/jr.jpeg (type: medical_claim)
2024-01-15 14:23:48,789 - scan.Scanner - INFO - Result saved: output/jr_result.json
```

Configure log level:

```python
import logging
logging.getLogger("scan").setLevel(logging.DEBUG)  # More verbose
```

### 6. **Comprehensive Docstrings**

Every class and public method has:
- Purpose description
- Args with types
- Returns with types
- Raises with exceptions
- Usage examples

```python
def start_scan(
    self,
    image_path: str,
    scan_type: ScanType = ScanType.MEDICAL_CLAIM,
    output_path: Optional[str] = None
) -> ScanResult:
    """
    Start scanning an image file.
    
    This method performs the complete scan workflow: image validation,
    OCR processing, field extraction, result structuring, and persistence.
    
    Args:
        image_path: Path to the image file to scan.
        scan_type: Type of scan to perform. 
                  Defaults to MEDICAL_CLAIM.
        output_path: Optional custom output JSON path. If not provided,
                    results are saved to output_dir.
    
    Returns:
        ScanResult object with scan data and status.
    
    Raises:
        FileNotFoundError: If image file doesn't exist.
        ValueError: If scan_type is invalid.
        Exception: If scan fails for any reason.
    
    Example:
        result = scanner.start_scan("document.jpg")
        if result.status == "success":
            print(result.data)
    """
```

### 7. **Scalability for Additional Scan Types**

Adding new scan types is simple:

```python
# 1. Add to ScanType enum
class ScanType(Enum):
    MEDICAL_CLAIM = "medical_claim"
    INSURANCE_CARD = "insurance_card"  # NEW
    RECEIPT = "receipt"                 # NEW

# 2. Add extraction logic to FieldExtractor
@classmethod
def _extract_insurance_card_fields(cls, lines):
    # Custom extraction for insurance cards
    ...

# 3. Update Scanner.start_scan()
if scan_type == ScanType.MEDICAL_CLAIM:
    fields = self.field_extractor.extract(results, img_h)
elif scan_type == ScanType.INSURANCE_CARD:
    fields = self.field_extractor.extract_insurance_card(results, img_h)
```

### 8. **Backward Compatibility**

Old code continues to work:

```python
# Old way (still works)
result_dict = scan("path/to/image.jpg")

# New way (recommended)
scanner = Scanner()
result = scanner.start_scan("path/to/image.jpg")
result_dict = result.to_dict()
```

---

## Usage Examples

### Example 1: Basic GUI Integration

```python
from scan import Scanner, ScanStatus

class MedicalFormScannerGUI:
    def __init__(self):
        self.scanner = Scanner(output_dir="scan_results")
    
    def on_scan_button_clicked(self, image_path):
        try:
            status_label.setText("Scanning...")
            
            result = self.scanner.start_scan(image_path)
            
            if result.status == "success":
                # Display results
                patient_name_input.setText(result.data["patient_name"])
                date_input.setText(result.data["date"])
                medication_input.setText(result.data["medications"])
                status_label.setText("✓ Scan successful")
            else:
                status_label.setText(f"✗ Scan failed: {result.error}")
                
        except Exception as e:
            status_label.setText(f"Error: {str(e)}")
```

### Example 2: Batch Processing

```python
from pathlib import Path
from scan import Scanner, ScanType

scanner = Scanner(output_dir="batch_results")
results = []

for image_path in Path("reports").glob("*.jpg"):
    try:
        result = scanner.start_scan(str(image_path))
        results.append(result.to_dict())
    except Exception as e:
        print(f"Failed: {image_path} - {e}")

# Save summary
import json
with open("batch_summary.json", "w") as f:
    json.dump(results, f, ensure_ascii=False, indent=2)
```

### Example 3: Monitoring & Status Tracking

```python
scanner = Scanner()
result = scanner.start_scan("image.jpg")

# Check status
print(scanner.get_status())  # ScanStatus.COMPLETE

# Access result details
print(result.status)         # "success"
print(result.processed_at)   # "2024-01-15T14:23:45"
print(result.data["patient_name"])  # "أحمد محمد"

# Inspect errors (if any)
if result.status == "error":
    print(f"Error: {result.error}")
```

### Example 4: Custom Output Path

```python
result = scanner.start_scan(
    "report.jpg",
    output_path="/custom/path/report_scan.json"
)
```

---

## File Structure

```
scan.py
├── Imports & Logging Setup
├── Enums
│   ├── ScanType (MEDICAL_CLAIM, etc.)
│   └── ScanStatus (IDLE, SCANNING, COMPLETE, ERROR)
├── Data Models
│   └── ScanResult (dataclass)
├── OCREngine (thread-safe singleton)
├── FieldExtractor (static methods)
├── Scanner (main backend class)
├── Legacy API (backward compatibility)
└── CLI & Test Block (if __name__ == "__main__")
```

---

## Testing

### Run Locally (CLI Mode)

```bash
# Single scan
python scan.py Reports/Batch6/jr.jpeg

# Custom output
python scan.py Reports/Batch6/jr.jpeg --output results/jr_custom.json
```

### Programmatic Test

```python
from scan import Scanner, ScanType, ScanStatus

# Create scanner
scanner = Scanner()

# Run scan
result = scanner.start_scan("test_image.jpg")

# Verify success
assert result.status == "success"
assert result.data["patient_name"] != ""
assert scanner.get_status() == ScanStatus.COMPLETE

# Verify result can be serialized
json_str = result.to_json()
assert isinstance(json_str, str)

print("✓ All tests passed!")
```

---

## Migration Guide (From Old API)

### Old Code
```python
import scan
result = scan.scan("image.jpg")
```

### New Code (Recommended)
```python
from scan import Scanner

scanner = Scanner()
result = scanner.start_scan("image.jpg")
data = result.to_dict()  # Get dictionary format
```

**Both work!** Old code continues to function, but new code gets better logging, error handling, and status tracking.

---

## Design Principles

1. **Decoupling**: No GUI code in `scan.py` - pure backend logic
2. **Single Responsibility**: Each class does one thing well
3. **Thread Safety**: OCREngine uses locks for concurrent access
4. **Structured Results**: Always return ScanResult, never raw dictionaries
5. **Comprehensive Logging**: Every important operation is logged
6. **Error Handling**: Exceptions are caught, logged, and included in results
7. **Extensibility**: New scan types can be added without modifying core logic
8. **Backward Compatibility**: Old code continues to work
9. **Type Hints**: Full type annotations for IDE support
10. **Documentation**: Docstrings for all public APIs

---

## Configuration & Customization

### Output Directory

```python
# Default: "output"
scanner = Scanner()

# Custom directory
scanner = Scanner(output_dir="/path/to/results")
```

### Log Level

```python
import logging

# Verbose logging
logging.getLogger("scan").setLevel(logging.DEBUG)

# Quiet mode
logging.getLogger("scan").setLevel(logging.WARNING)
```

### Add Custom Field Extraction

```python
from scan import FieldExtractor

class CustomExtractor(FieldExtractor):
    @classmethod
    def extract(cls, results, img_h):
        base_fields = super().extract(results, img_h)
        base_fields["custom_field"] = cls._my_custom_extraction(results)
        return base_fields
    
    @classmethod
    def _my_custom_extraction(cls, results):
        # Your custom logic
        return "value"
```

---

## Performance Notes

- **OCR Initialization**: First call to `OCREngine()` loads model (~30-60s)
- **Subsequent Scans**: Reuse same scanner instance - OCR engine cached
- **Memory**: Thread-safe singleton ensures only one OCR model in memory
- **Image Upscaling**: Automatic for images < 1800px for better OCR accuracy

```python
# Good: Reuse same scanner
scanner = Scanner()
for image in images:
    result = scanner.start_scan(image)

# Avoid: Creates new OCR engine each time
for image in images:
    scanner = Scanner()  # Don't do this!
    result = scanner.start_scan(image)
```

---

## Summary of Changes

| Aspect | Before | After |
|--------|--------|-------|
| **Architecture** | Procedural functions | Class-based OOP |
| **OCR Management** | Global variable | Thread-safe singleton |
| **Error Handling** | Basic try/catch | Comprehensive with logging |
| **API** | Various functions | Single Scanner class |
| **Status Tracking** | None | ScanStatus enum |
| **Results Format** | Dictionary (implicit) | ScanResult dataclass |
| **Logging** | print() statements | Python logging module |
| **Docstrings** | Minimal | Complete with examples |
| **Extensibility** | Limited | Full support for new types |
| **GUI Readiness** | N/A | Production-ready |
| **Type Hints** | None | Full annotations |

---

## Next Steps

1. **Import into GUI**: `from scan import Scanner`
2. **Initialize**: `scanner = Scanner()`
3. **Call**: `result = scanner.start_scan(image_path)`
4. **Handle**: Check `result.status` and `result.error`
5. **Display**: Use `result.data` to populate UI fields

The backend is now ready for GUI integration! 🚀
