# Quick Reference: Using Scanner in Your GUI

## 1️⃣ Initialize (Usually in __init__)

```python
from scan import Scanner

class YourGUIApp:
    def __init__(self):
        # Create scanner instance (OCR loads on first use)
        self.scanner = Scanner(output_dir="output")
```

## 2️⃣ Trigger Scan (Button Click Handler)

```python
def on_scan_button_clicked(self, image_path):
    """Handle scan button click from GUI."""
    
    # Show loading state
    self.status_label.setText("Scanning...")
    self.scan_button.setEnabled(False)
    
    try:
        # This is the ONLY line you need to call the backend
        result = self.scanner.start_scan(image_path)
        
        # Check if scan succeeded
        if result.status == "success":
            # Populate form from extracted data
            self.populate_form(result.data)
            self.status_label.setText("✓ Scan Complete")
        else:
            # Show error
            self.status_label.setText(f"Scan Failed: {result.error}")
            
    except FileNotFoundError:
        self.status_label.setText("Image file not found")
    except Exception as e:
        self.status_label.setText(f"Error: {str(e)}")
    
    finally:
        self.scan_button.setEnabled(True)
```

## 3️⃣ Display Results

```python
def populate_form(self, data):
    """Fill form fields with scanned data."""
    
    self.patient_name_input.setText(data.get("patient_name", ""))
    self.date_input.setText(data.get("date", ""))
    self.patient_id_input.setText(data.get("patient_id", ""))
    self.insurance_id_input.setText(data.get("insurance_id", ""))
    self.provider_input.setText(data.get("provider", ""))
    self.medications_input.setText(data.get("medications", ""))
    self.stamp_input.setPlainText(data.get("stamps", ""))
```

## 4️⃣ Get Current Result

```python
# Any time after a scan
result = self.scanner.get_results()

if result:
    print(f"Last scanned: {result.filename}")
    print(f"Status: {result.status}")
    if result.status == "success":
        print(result.data)
```

## 5️⃣ Check Scanner Status

```python
from scan import ScanStatus

status = self.scanner.get_status()

if status == ScanStatus.IDLE:
    print("Scanner ready")
elif status == ScanStatus.SCANNING:
    print("Scan in progress")
elif status == ScanStatus.COMPLETE:
    print("Last scan completed")
elif status == ScanStatus.ERROR:
    print("Last scan had an error")
```

## 6️⃣ Reset Scanner Between Scans

```python
def on_new_form_clicked(self):
    """Clear form and reset scanner for new scan."""
    self.scanner.reset()
    self.clear_all_fields()
```

## 7️⃣ Export Results to JSON

```python
def on_save_results_clicked(self):
    """Save current results to file."""
    
    result = self.scanner.get_results()
    if not result:
        self.show_message("No scan results to save")
        return
    
    # Export as JSON
    json_str = result.to_json()
    
    # Or as dictionary
    data_dict = result.to_dict()
    
    with open("saved_scan.json", "w", encoding="utf-8") as f:
        f.write(json_str)
```

---

## 📊 Result Dictionary Structure

After `scanner.start_scan()`, use `result.data`:

```python
result.data = {
    "filename": "jr.jpeg",              # Original filename
    "patient_name": "أحمد محمد",        # Extracted name
    "date": "2024/01/15",               # Extracted date
    "patient_id": "0451234",            # 7-digit claim ID
    "insurance_id": "12345678",         # Insurance number
    "provider": "مستشفى السلام",        # Hospital/clinic name
    "medications": "Tablet; Syrup",     # Medication list
    "stamps": "الدكتور علي محمود"      # Doctor signature/seal info
}
```

---

## 🚨 Error Handling

All errors are in `result.error`:

```python
result = self.scanner.start_scan("image.jpg")

if result.status == "error":
    error_msg = result.error
    # error_msg contains:
    # - "Cannot read image: ..."
    # - "Unknown scan type: ..."
    # - Other OCR/extraction errors
    
    self.show_error_dialog(error_msg)
```

---

## 📋 ScanResult Object

Every `start_scan()` returns a `ScanResult` with:

```python
result.filename      # str - "document.jpg"
result.scan_type     # str - "medical_claim"
result.status        # str - "success" or "error"
result.data          # dict - extracted fields
result.error         # str - error message (if failed)
result.processed_at  # str - "2024-01-15T14:23:45"

# Methods:
result.to_dict()     # → dictionary (JSON-serializable)
result.to_json()     # → JSON string
```

---

## ⚡ Advanced: Batch Processing in GUI

```python
def on_batch_scan_clicked(self):
    """Scan multiple images."""
    from pathlib import Path
    
    image_dir = "reports"
    results = []
    
    for i, image_file in enumerate(Path(image_dir).glob("*.jpg")):
        # Update progress
        self.progress_bar.setValue(i)
        self.status_label.setText(f"Scanning {image_file.name}...")
        
        # Refresh UI to show progress
        self.app.processEvents()
        
        try:
            result = self.scanner.start_scan(str(image_file))
            results.append(result)
        except Exception as e:
            print(f"Failed: {image_file.name} - {e}")
    
    self.progress_bar.setValue(100)
    self.status_label.setText(f"Batch complete: {len(results)} scans")
```

---

## 🔧 Configuration

```python
# Custom output directory
scanner = Scanner(output_dir="my_scan_results")

# Enable debug logging
import logging
logging.getLogger("scan").setLevel(logging.DEBUG)

# Use custom output path for a specific scan
result = scanner.start_scan(
    image_path="report.jpg",
    output_path="custom_results/report_output.json"
)
```

---

## ✅ Best Practices

1. **Create once, reuse**:
   ```python
   # ✓ Good
   self.scanner = Scanner()  # In __init__
   result = self.scanner.start_scan(img)
   
   # ✗ Bad (creates new OCR engine each time)
   result = Scanner().start_scan(img)
   ```

2. **Always check status**:
   ```python
   if result.status == "success":
       use_data(result.data)
   else:
       show_error(result.error)
   ```

3. **Handle exceptions**:
   ```python
   try:
       result = self.scanner.start_scan(path)
   except FileNotFoundError:
       # Handle missing file
   except Exception as e:
       # Handle other errors
   ```

4. **Reset between forms**:
   ```python
   def new_form():
       self.scanner.reset()  # Clear old results
       self.clear_ui()
   ```

5. **Use descriptive output paths**:
   ```python
   result = self.scanner.start_scan(
       image,
       output_path=f"results/{patient_id}_{date}.json"
   )
   ```

---

## 🔍 Debugging

Enable detailed logging:

```python
import logging

# Show all operations
logger = logging.getLogger("scan")
logger.setLevel(logging.DEBUG)

handler = logging.StreamHandler()
handler.setFormatter(logging.Formatter(
    '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
))
logger.addHandler(handler)

# Now run scan
result = scanner.start_scan("image.jpg")
```

---

## 📄 Complete Example

```python
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QPushButton, QLabel, QLineEdit
from scan import Scanner

class ScannerWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.scanner = Scanner()
        self.init_ui()
    
    def init_ui(self):
        layout = QVBoxLayout()
        
        self.status = QLabel("Ready")
        self.patient_name_field = QLineEdit()
        self.date_field = QLineEdit()
        self.scan_btn = QPushButton("Scan Image")
        
        self.scan_btn.clicked.connect(self.scan_image)
        
        layout.addWidget(self.status)
        layout.addWidget(self.patient_name_field)
        layout.addWidget(self.date_field)
        layout.addWidget(self.scan_btn)
        
        self.setLayout(layout)
    
    def scan_image(self):
        self.status.setText("Scanning...")
        self.scan_btn.setEnabled(False)
        
        try:
            result = self.scanner.start_scan("test_image.jpg")
            
            if result.status == "success":
                self.patient_name_field.setText(result.data["patient_name"])
                self.date_field.setText(result.data["date"])
                self.status.setText("✓ Scan successful")
            else:
                self.status.setText(f"Error: {result.error}")
        
        except Exception as e:
            self.status.setText(f"Error: {str(e)}")
        
        finally:
            self.scan_btn.setEnabled(True)
```

That's it! 🎉 You now have a production-ready backend for your GUI.
