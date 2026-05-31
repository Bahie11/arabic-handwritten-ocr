# Implementation Plan: Document Scanner Backend & Frontend

**Project:** InsurTech Hackathon  
**Feature:** Document Scanner Backend & Frontend  
**Branch:** `001-document-scanner-backend`  
**Plan Version:** 1.0  
**Last Updated:** April 2026

---

## Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [system Components](#system-components)
3. [Data Flow](#data-flow)
4. [Module Descriptions](#module-descriptions)
5. [API Specifications](#api-specifications)
6. [Development Phases](#development-phases)
7. [Project Structure](#project-structure)
8. [Testing Strategy](#testing-strategy)
9. [Deployment & Launch](#deployment--launch)
10. [Known Issues & Limitations](#known-issues--limitations)

---

## Architecture Overview

### High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                      USER LAYER                                  │
│                   (Tkinter GUI)                                  │
│  ScannerGUI: Upload | Scan | View Results | View History        │
└────────────────────────┬────────────────────────────────────────┘
                         │ User actions
                         │ (file select, scan trigger)
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│                  INTERACTION LAYER                               │
│              (Event Handlers & Controllers)                      │
│  • File validation  • Threading  • Results formatting            │
└────────────────────────┬────────────────────────────────────────┘
                         │ Method calls
                         │ (load_image, start_scan, get_results)
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│                   BUSINESS LOGIC LAYER                           │
│                 (Backend Processing)                             │
│  Scanner: Image analysis | Metadata extraction | Validation     │
│  ScanResult: Dataclass for structured results                   │
└────────────────────────┬────────────────────────────────────────┘
                         │ File operations
                         │ Image I/O
                         ▼
┌─────────────────────────────────────────────────────────────────┐
│                  EXTERNAL RESOURCES                              │
│  • Filesystem (images)  • PIL/Pillow (image processing)        │
│  • Logging (audit trail)  • Output files (JSON/CSV)            │
└─────────────────────────────────────────────────────────────────┘
```

### Architecture Pattern: Strict MVC

**Model (Backend - `scan_new.py`):**
- Pure business logic, no UI code
- `Scanner` class: image analysis
- `ScanResult` dataclass: structured data
- No dependencies on Tkinter
- Can be tested independently
- Can be used by multiple frontends

**View & Controller (Frontend - `gui.py`):**
- `ScannerGUI` class: Tkinter components + event handlers
- Handles user interaction
- Delegates processing to Model
- Formats results for display
- Runs processing in background thread

**Benefits of MVC:**
- ✓ Easy to test Model without GUI
- ✓ Easy to replace GUI (Flask API, web, CLI, etc.)
- ✓ Clean separation of concerns
- ✓ Reusable business logic
- ✓ Easier to maintain and extend

---

## System Components

### Phase 1 Components (Complete)

#### 1. Backend Scanner (`scan_new.py`)

**Purpose:** Analyze images and extract metadata

**Key Classes:**
- `Scanner`: Main analysis engine
- `ScanResult`: Data container (dataclass)

**Key Methods:**
```python
# Initialize
scanner = Scanner()

# Load image (validate path, extension, existence)
success = scanner.load_image("path/to/image.jpg")

# Analyze image
success = scanner.start_scan()

# Get results
result = scanner.get_results()

# Convert results
data_dict = result.to_dict()
text = result.to_formatted_string()
```

**Error Handling:**
- File not found → Error message in result
- Invalid format → Error message in result
- PIL read error → Error message in result
- All exceptions caught, logged, returned to caller

**Dependencies:**
- `os`, `sys`, `logging` (stdlib)
- `pathlib.Path` (stdlib)
- `dataclasses` (stdlib)
- `datetime` (stdlib)
- `PIL.Image` (optional, graceful fallback if missing)

**Performance:**
- Load image: <50ms
- Analyze image: <100ms
- Total scan time: <150ms (typical)

---

#### 2. Tkinter GUI (`gui.py`)

**Purpose:** User interface for file upload and results display

**Key Classes:**
- `ScannerGUI`: Main GUI application

**Key Methods:**
```python
# Initialize GUI
app = ScannerGUI(root)

# Internal event handlers (not called directly by users):
app._build_ui()                      # Build UI elements
app._on_upload_clicked()             # Handle upload button
app._on_scan_clicked()               # Handle scan button
app._run_scan()                      # Background scanning thread
app._show_results(result)            # Display results
app._show_error(error)               # Display error
app._set_results(text)               # Update results text box
```

**UI Components:**
```
Window (800x600, resizable)
├── Frame: Top controls
│   ├── Button: Upload File (file dialog)
│   ├── Button: Scan (triggers processing)
│   └── Label: Status (Ready / Scanning / Done / Error)
│
└── Frame: Results
    └── ScrolledText: Results display (read-only)
        ├── File metadata
        ├── Scan results
        ├── Error messages
        └── Timestamps
```

**Threading Model:**
```
Main Thread (GUI):
  ├─ Display UI
  ├─ Listen for button clicks
  └─ Update results display

Scan Thread (Background):
  ├─ scanner.load_image()
  ├─ scanner.start_scan()
  └─ scanner.get_results()
  
Result: Thread-safe via queue
```

**Error Handling:**
- Invalid selection → messagebox error
- File not found → messagebox error
- Scan error → Display in results box
- Threading error → Catch, log, display

**Dependencies:**
- `tkinter` (stdlib)
- `tkinter.filedialog` (stdlib)
- `tkinter.messagebox` (stdlib)
- `tkinter.scrolledtext` (stdlib)
- `threading` (stdlib)
- `scan_new.Scanner` (internal)

**Performance:**
- GUI launch: <500ms
- Button response: <100ms
- Scanning: 100-200ms (backend)
- Results display: <100ms

---

### Phase 2 Components (To Be Created)

#### 3. Output Writer (`src/output_writer.py`)

**Purpose:** Export scan results to JSON and CSV formats

**Planned Classes:**
```python
class OutputWriter:
    def write_json(results: List[ScanResult], path: str) -> bool
    def write_csv(results: List[ScanResult], path: str) -> bool
    def write_batch_json(batch_id: str, results: List[ScanResult]) -> str
    def append_csv(result: ScanResult, path: str) -> bool

class LogManager:
    def setup_logging() -> Logger
    def rotate_logs() -> None
    def get_log_file() -> str
```

**Output Formats:**

JSON:
```json
{
  "scan_id": "uuid",
  "timestamp": "2026-04-18T14:30:45Z",
  "user": "operator_name",
  "results": [
    {
      "filename": "insurance_doc.jpg",
      "status": "success",
      "error_message": null,
      "file_size_mb": 2.5,
      "file_format": "jpg",
      "dimensions": "1920x1080",
      "color_mode": "RGB",
      "is_readable": true,
      "analysis_time_ms": 125.4,
      "scanned_at": "2026-04-18T14:30:45Z"
    }
  ]
}
```

CSV:
```csv
scan_timestamp,filename,status,error_message,file_size_mb,format,dimensions,color_mode,readable,analysis_time_ms
2026-04-18T14:30:45Z,insurance_doc.jpg,success,,2.5,jpg,1920x1080,RGB,true,125.4
```

**Dependencies:**
- `json` (stdlib)
- `csv` (stdlib)
- `logging` (stdlib)
- `uuid` (stdlib)
- `datetime` (stdlib)
- `pathlib.Path` (stdlib)

---

#### 4. Error Handler (`src/error_handler.py`)

**Purpose:** Centralized exception handling and user-friendly messages

**Planned Classes:**
```python
class ScanException(Exception):
    """Base exception for scanner errors"""
    pass

class FileNotFoundException(ScanException):
    pass

class InvalidFormatException(ScanException):
    pass

class CorruptedFileException(ScanException):
    pass

class PermissionDeniedException(ScanException):
    pass

class ErrorHandler:
    @staticmethod
    def get_user_message(exception: Exception) -> str
    @staticmethod
    def log_error(exception: Exception, context: str) -> None
    @staticmethod
    def is_recoverable(exception: Exception) -> bool
```

**Error Mapping:**
```python
{
    FileNotFoundError: ("File not found", "Please select a valid file"),
    IsADirectoryError: ("Invalid selection", "Please select a file, not a folder"),
    PermissionError: ("Permission denied", "Check file permissions"),
    PIL.UnidentifiedImageError: ("Invalid image", "File is corrupted or not an image"),
    IOError: ("Read error", "Cannot read file"),
}
```

**Dependencies:**
- `logging` (stdlib)
- `traceback` (stdlib)
- `sys` (stdlib)

---

### Existing Supporting Components

#### Model Training (`model.py`)
- Separate subsystem for training OCR models
- Uses PyTorch for training
- Not part of document scanner (separate feature)
- Located at project root

#### Data Extraction (`src/extractor.py`)
- Separate subsystem for extracting structured data
- Uses trained models to extract fields
- Not part of document scanner (separate feature)
- Future integration point for scanner

#### Fraud Detection (`src/fraud_engine.py`)
- Separate subsystem for fraud detection
- Not part of document scanner
- Future integration point for scanner

---

## Data Flow

### Use Case 1: User Scans a Document (Happy Path)

```
User                         GUI (gui.py)               Backend (scan_new.py)
  │                            │                               │
  ├──(1) Click Upload ────────>│                               │
  │                            │                               │
  │                       File Dialog                          │
  │                       Opens                                │
  │                            │                               │
  ├──(2) Select file ────────>│                               │
  │                            │                               │
  │                            │                               │
  ├──(3) Click Scan ──────────>│                               │
  │                            │                               │
  │                            ├──(4) load_image() ──────────>│
  │                            │                              │
  │                            │  Validate file              │◄──(5) Return True
  │                            │
  │                            ├──(6) start_scan() ────────────>│
  │                            │                              │
  │                            │  Open with PIL             │
  │                            │  Extract metadata          │
  │                            │  Create ScanResult         │
  │                            │◄──(7) Return True
  │                            │
  │                            ├──(8) get_results() ────────────>│
  │                            │                              │
  │                            │◄──(9) Return ScanResult
  │                            │
  │                            ├──(10) Format results
  │                            │
  │  Display Results       <───┤
  │                            │
```

**Steps:**
1. User clicks "Upload File" button
2. Tkinter file dialog opens
3. User selects image file (e.g., `insurance_doc.jpg`)
4. Dialog closes, filename displayed
5. User clicks "Scan" button
6. GUI spawns background thread
7. Thread calls `scanner.load_image(filepath)`
8. Scanner validates file, returns True
9. Thread calls `scanner.start_scan()`
10. Scanner opens image with PIL, extracts metadata
11. Scanner creates ScanResult object
12. Thread calls `scanner.get_results()`
13. Thread gets ScanResult object
14. Thread formats results to string
15. Thread signals main GUI thread
16. GUI updates results display
17. Status changes to "Done"

**Timeline:**
- File upload dialog: User time (variable)
- scanning (background): 100-200ms
- Results display: <50ms

---

### Use Case 2: Invalid File (Error Path)

```
User                         GUI (gui.py)               Backend (scan_new.py)
  │                            │                               │
  ├──(1) Click Upload ────────>│                               │
  │                            │ File Dialog                   │
  │                            │                               │
  ├──(2) Select .pdf file ───>│                               │
  │                            │                               │
  ├──(3) Click Scan ──────────>│                               │
  │                            │                               │
  │                            ├──(4) load_image() ────────────>│
  │                            │                              │
  │                            │  Check extension           │
  │                            │  Invalid: .pdf             │
  │                            │  Create error ScanResult   │
  │                            │◄──(5) Return False
  │                            │
  │                            ├──(6) get_results() ────────────>│
  │                            │                              │
  │                            │◄──(7) Return Error ScanResult
  │                            │
  │                            ├──(8) Format error message
  │                            │
  │  Display Error        <───┤
  │  "Invalid format. Sup     │
  │   Supported: jpg, ..."     │
  │                            │
```

**Steps:**
1. User selects .pdf file
2. User clicks "Scan"
3. Backend validates extension
4. Extension not in supported list
5. Scanner creates error ScanResult
6. ScanResult.status = "error"
7. ScanResult.error_message = "Invalid format"
8. GUI displays error message
9. User can select different file and retry

---

## Module Descriptions

### `scan_new.py` - Backend Scanner Engine

**File Location:** `d:\InsurTech hackathon\scan_new.py`

**File Size:** ~180 lines

**Purpose:** 
Standalone image scanning and analysis engine. Zero UI code. Can be imported and used by any frontend.

**Key Components:**

```python
# ──────────────────────────────────────────────────────────────
# 1. DATA STRUCTURE: ScanResult
# ──────────────────────────────────────────────────────────────

@dataclass
class ScanResult:
    """
    Immutable result container for scan operation.
    Can be converted to dict() or formatted_string().
    """
    
    filename: str                    # Scanned file name
    status: str                      # "success" or "error"
    error_message: Optional[str]     # Error details if failed
    file_size_bytes: int            # File size in bytes
    file_format: str                # File extension (jpg, png, etc)
    image_width: Optional[int]      # Image width (pixels)
    image_height: Optional[int]     # Image height (pixels)
    image_mode: Optional[str]       # Color mode (RGB, RGBA, L, etc)
    is_readable: bool               # File successfully opened
    analysis_time_ms: float         # Scan time in milliseconds
    scanned_at: str                 # ISO 8601 timestamp
    
    # Methods:
    def to_dict() -> Dict[str, Any]
    def to_formatted_string() -> str

# ──────────────────────────────────────────────────────────────
# 2. MAIN CLASS: Scanner
# ──────────────────────────────────────────────────────────────

class Scanner:
    """
    Image scanning and analysis engine.
    
    Usage:
        scanner = Scanner()
        if scanner.load_image("path/to/image.jpg"):
            if scanner.start_scan():
                result = scanner.get_results()
                print(result.to_formatted_string())
    """
    
    def __init__(self):
        """Initialize scanner with logger."""
        self.logger = logging.getLogger(...)
        self.image_path: Optional[str] = None
        self.result: Optional[ScanResult] = None
    
    def load_image(self, file_path: str) -> bool:
        """
        Validate and load image file.
        
        Returns:
            True if file exists and is valid format
            False if file not found or invalid
        """
        # 1. Convert path to string
        # 2. Check file exists
        # 3. Check file extension in supported list
        # 4. Set self.image_path
        # 5. Return success/failure
    
    def start_scan(self) -> bool:
        """
        Analyze loaded image.
        
        Returns:
            True if scan completed
            False if error occurred
        """
        # 1. Check image_path is set
        # 2. Get file size
        # 3. Open with PIL
        # 4. Extract metadata:
        #    - Width, height
        #    - Color mode
        #    - Format
        # 5. Measure analysis time
        # 6. Create ScanResult
        # 7. Return success/failure
    
    def get_results(self) -> Optional[ScanResult]:
        """
        Get scan results.
        
        Returns:
            ScanResult object if available
            None if no scan has been run
        """
        return self.result
    
    # Private helper methods:
    def _create_error_result(self, error: str) -> ScanResult:
        """Create error result object when scan fails."""
```

**Supported Image Formats:**
- JPEG (.jpg, .jpeg)
- PNG (.png)
- BMP (.bmp)
- GIF (.gif)
- TIFF (.tif, .tiff)
- WebP (.webp)

**Error Handling:**
- File not found: Create error ScanResult
- Invalid format: Create error ScanResult
- PIL read error: Create error ScanResult
- All exceptions logged to rotate logging

**Dependencies:**
- `os`, `sys`, `logging` (stdlib)
- `pathlib.Path` (stdlib)
- `dataclasses` (stdlib)
- `datetime` (stdlib)
- `PIL.Image` (optional - graceful fallback if not installed)

**Testing:**
- Tested with real insurance document images
- Handles corrupted images gracefully
- Returns errors without crashing

---

### `gui.py` - Tkinter GUI Frontend

**File Location:** `d:\InsurTech hackathon\gui.py`

**File Size:** ~220 lines

**Purpose:**
User interface for image scanning. Delegates all processing to backend scanner. Handles user interaction and results display.

**Key Components:**

```python
# ──────────────────────────────────────────────────────────────
# MAIN CLASS: ScannerGUI
# ──────────────────────────────────────────────────────────────

class ScannerGUI:
    """
    Tkinter GUI for image scanning.
    
    Delegates processing to scan_new.Scanner.
    Handles only UI and user interaction.
    
    Usage:
        root = tk.Tk()
        app = ScannerGUI(root)
        root.mainloop()
    """
    
    def __init__(self, root: tk.Tk):
        """Initialize GUI."""
        self.root = root
        self.root.title("Image Scanner")
        self.root.geometry("800x600")
        
        self.scanner = Scanner()          # Backend instance
        self.selected_file: Optional[str] = None
        self.is_scanning: bool = False
        
        self._build_ui()                  # Create UI elements
    
    def _build_ui(self):
        """Build UI elements."""
        # Create frames
        # Add buttons: Upload, Scan
        # Add status label
        # Add results text box (scrolled)
        # Bind button clicks
    
    def _on_upload_clicked(self) -> None:
        """Handle Upload button click."""
        # Open file dialog
        # Filter to image types
        # Get selected file
        # Display filename
    
    def _on_scan_clicked(self) -> None:
        """Handle Scan button click."""
        # Check file selected
        # Spawn background thread
        # Call _run_scan() in thread
    
    def _run_scan(self) -> None:
        """Run scan in background thread."""
        # Update status to "Scanning..."
        # Call scanner.load_image()
        # Call scanner.start_scan()
        # Get results
        # Queue result for GUI thread
    
    def _show_results(self, result: ScanResult) -> None:
        """Display scan results."""
        # Format result to string
        # Update results text box
        # Update status to "Done"
    
    def _show_error(self, error: str) -> None:
        """Display error to user."""
        # Show messagebox with error
        # Update status to "Error"
    
    def _set_results(self, text: str) -> None:
        """Update results display."""
        # Clear text box
        # Insert new text
        # Scroll to top

# ──────────────────────────────────────────────────────────────
# MAIN ENTRY POINT
# ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    root = tk.Tk()
    app = ScannerGUI(root)
    root.mainloop()
```

**UI Layout:**

```
┌──────────────────────────────────────────┐
│ Image Scanner - Insurance Document Scan  │
├──────────────────────────────────────────┤
│                                          │
│ [Upload File]   [🔍 Scan]               │
│ Status: Ready                            │
│                                          │
│ ┌──────────────────────────────────────┐│
│ │ Results:                             ││
│ │ (scrollable text area)               ││
│ │                                      ││
│ │ [Selected file shows here]           ││
│ │ [Scan results show here]             ││
│ │ [Error messages show here]           ││
│ │                                      ││
│ └──────────────────────────────────────┘│
│                                          │
└──────────────────────────────────────────┘
```

**Threading Model:**

```
Main Thread (GUI):
  - Tkinter event loop
  - Wait for button clicks
  - Display results
  - NOT doing heavy processing

Scan Thread (Background):
  - Run scanner.load_image()
  - Run scanner.start_scan()
  - Get scanner.get_results()
  - Signal completion to main thread

Communication: queue.Queue (thread-safe)
```

**Error Handling:**
- File dialog canceled: Do nothing
- No file selected: Show error messagebox
- Scan fails: Display error in results box
- Thread exception: Catch, log, display

**Dependencies:**
- `tkinter` (stdlib)
- `tkinter.filedialog` (stdlib)
- `tkinter.messagebox` (stdlib)
- `tkinter.scrolledtext` (stdlib)
- `threading` (stdlib)
- `pathlib.Path` (stdlib)
- `scan_new.Scanner` (internal)

**Testing:**
- Tested with real insurance document images
- UI remains responsive during scanning
- Results display correctly

---

## API Specifications

### Backend API: `Scanner` Class

#### Method: `__init__(self)`

**Signature:**
```python
def __init__(self) -> None
```

**Purpose:** Initialize scanner instance

**Parameters:** None

**Returns:** None

**Raises:** None

**Side Effects:**
- Creates logger
- Initializes instance variables to None

**Example:**
```python
scanner = Scanner()
```

---

#### Method: `load_image(self, file_path: str) -> bool`

**Signature:**
```python
def load_image(self, file_path: str) -> bool
```

**Purpose:** Validate and load image file

**Parameters:**
- `file_path` (str): Path to image file

**Returns:**
- `True` if file exists and is valid format
- `False` if file not found or invalid

**Raises:** None (exceptions are caught and logged)

**Side Effects:**
- Sets `self.image_path` if successful
- Logs operation
- Validates file extension

**Valid Extensions:**
- .jpg, .jpeg, .png, .bmp, .gif, .tiff, .webp

**Example:**
```python
success = scanner.load_image("C:/Documents/report.jpg")
if success:
    print("File loaded")
else:
    print("File not found")
```

---

#### Method: `start_scan(self) -> bool`

**Signature:**
```python
def start_scan(self) -> bool
```

**Purpose:** Analyze loaded image

**Parameters:** None

**Returns:**
- `True` if scan completed
- `False` if error occurred

**Raises:** None (exceptions are caught and logged)

**Side Effects:**
- Opens image with PIL
- Extracts metadata
- Creates ScanResult object
- Sets `self.result`
- Logs operation

**Metadata Extracted:**
- Image dimensions (width, height)
- Color mode (RGB, RGBA, L, etc)
- File format (detected or inferred)
- File size (bytes)
- Scan time (milliseconds)
- Timestamp (ISO 8601)

**Example:**
```python
success = scanner.start_scan()
if success:
    print("Scan completed")
else:
    print("Scan failed")
```

---

#### Method: `get_results(self) -> Optional[ScanResult]`

**Signature:**
```python
def get_results(self) -> Optional[ScanResult]
```

**Purpose:** Get scan results

**Parameters:** None

**Returns:**
- `ScanResult` object if scan completed
- `None` if no scan has been run

**Raises:** None

**Side Effects:** None (read-only)

**Example:**
```python
result = scanner.get_results()
if result:
    print(f"Status: {result.status}")
    print(f"Size: {result.file_size_bytes} bytes")
    print(result.to_formatted_string())
```

---

### Data Structure: `ScanResult` Dataclass

**Definition:**
```python
@dataclass
class ScanResult:
    filename: str                    # Scanned file name
    status: str                      # "success" or "error"
    error_message: Optional[str]     # Error details if failed
    file_size_bytes: int            # File size in bytes
    file_format: str                # File format (jpg, png, etc)
    image_width: Optional[int]      # Image width (pixels)
    image_height: Optional[int]     # Image height (pixels)
    image_mode: Optional[str]       # Color mode (RGB, RGBA, etc)
    is_readable: bool               # Is file readable
    analysis_time_ms: float         # Scan time (milliseconds)
    scanned_at: str                 # ISO 8601 timestamp
```

**Fields:**

| Field | Type | Description |
|-------|------|-------------|
| `filename` | str | Name of scanned file (from path) |
| `status` | str | "success" or "error" |
| `error_message` | Optional[str] | Error message if status is "error", else None |
| `file_size_bytes` | int | File size in bytes |
| `file_format` | str | File format (jpg, png, bmp, etc) |
| `image_width` | Optional[int] | Image width in pixels, None if error |
| `image_height` | Optional[int] | Image height in pixels, None if error |
| `image_mode` | Optional[str] | Color mode (RGB, RGBA, L, etc), None if error |
| `is_readable` | bool | True if file opened successfully |
| `analysis_time_ms` | float | Time to scan in milliseconds |
| `scanned_at` | str | ISO 8601 timestamp |

**Methods:**

#### `to_dict() -> Dict[str, Any]`
```python
def to_dict(self) -> Dict[str, Any]:
    """Convert to dictionary for JSON export."""
    return {
        'filename': self.filename,
        'status': self.status,
        'error_message': self.error_message,
        'file_size_mb': round(self.file_size_bytes / (1024 * 1024), 2),
        'file_format': self.file_format,
        'dimensions': f'{self.image_width}x{self.image_height}' if self.image_width else 'unknown',
        'color_mode': self.image_mode,
        'is_readable': self.is_readable,
        'analysis_time_ms': round(self.analysis_time_ms, 1),
        'scanned_at': self.scanned_at,
    }
```

**Returns:** Dictionary representation

**Example:**
```python
result = scanner.get_results()
data = result.to_dict()
print(data)
# Output: {'filename': 'report.jpg', 'status': 'success', ...}
```

---

#### `to_formatted_string() -> str`
```python
def to_formatted_string(self) -> str:
    """Convert to human-readable formatted string."""
    # Returns multi-line string with formatted results
```

**Returns:** Multi-line formatted string

**Format:**
```
📄 Filename: insurance_doc.jpg
✓ Status: success
📦 File Size: 2500.5 KB
🎨 Format: jpg
📐 Dimensions: 1920x1080 px
🌈 Color Mode: RGB
✓ Readable: Yes
⏱ Scan Time: 125.4ms
🕐 Scanned: 2026-04-18T14:30:45Z
```

**Example:**
```python
result = scanner.get_results()
print(result.to_formatted_string())
```

---

### Frontend Integration: `ScannerGUI` Class

#### Constructor: `__init__(self, root: tk.Tk)`

**Signature:**
```python
def __init__(self, root: tk.Tk) -> None
```

**Purpose:** Initialize GUI application

**Parameters:**
- `root` (tk.Tk): Tkinter root window

**Example:**
```python
root = tk.Tk()
app = ScannerGUI(root)
root.mainloop()
```

---

## Development Phases

### Phase 1: Backend & Frontend Development (Current - Complete)

**Objectives:**
1. ✓ Implement `Scanner` class in `scan_new.py`
2. ✓ Implement `ScanResult` dataclass
3. ✓ Implement `ScannerGUI` class in `gui.py`
4. ✓ Test with real insurance documents
5. ✓ Document architecture

**Deliverables:**
- ✓ `scan_new.py` (180 lines)
- ✓ `gui.py` (220 lines)
- ✓ `APPLICATION_STRUCTURE.md`
- ✓ `spec.md` (this document)
- ✓ `plan.md` (this document)

**Testing:**
- ✓ Backend tested with real insurance images
- ✓ Frontend tested with real insurance images
- ✓ Error handling verified
- ✓ UI responsiveness verified

**Duration:** Complete (Estimated 3-5 days)

---

### Phase 2: Result Persistence & Error Handling (P2 - Future)

**Objectives:**
1. Implement result persistence (JSON/CSV)
2. Implement enhanced error handling
3. Add scan history to GUI
4. Create comprehensive tests

**Deliverables:**
- `src/output_writer.py`
- `src/log_manager.py`
- `src/error_handler.py`
- `tests/test_scanner.py`
- `tests/test_gui.py`
- Updated `gui.py` (history view)

**Tasks:**

1. **JSON/CSV Export** (2 days)
   - Implement `OutputWriter` class
   - Write `ScanResult` to JSON
   - Write `ScanResult` to CSV
   - Add export button to GUI

2. **Enhanced Logging** (1 day)
   - Implement `LogManager` class
   - Daily log rotation
   - Audit trail generation
   - Add "View Logs" button to GUI

3. **Error Handling** (1 day)
   - Implement `ErrorHandler` class
   - Custom exception types
   - User-friendly messages
   - Error recovery mechanisms

4. **Testing** (1 day)
   - Unit tests for `Scanner`
   - Unit tests for GUI
   - Integration tests
   - Error scenario tests

5. **GUI Enhancements** (1 day)
   - Add scan history view
   - Add settings dialog
   - Add export results button
   - Add batch upload

**Duration:** Estimated 6-8 days

---

### Phase 3: OCR Integration & Advanced Features (P3 - Future)

**Objectives:**
1. Integrate Tesseract or EasyOCR
2. Extract text from documents
3. Add REST API layer
4. Build web dashboard

**Not Part of Current Specification**

---

## Project Structure

### Complete Directory Organization

```
d:\InsurTech hackathon\
│
├── 📄 scan_new.py                    ✓ Backend scanner engine
├── 📄 gui.py                         ✓ Tkinter frontend
├── 📄 model.py                       Training orchestrator
├── 📄 requirements.txt               Dependencies
│
├── 📁 src/                           Source code modules
│   ├── 📄 __init__.py
│   ├── 📄 output_writer.py           ⏳ (Phase 2) Result export
│   ├── 📄 log_manager.py             ⏳ (Phase 2) Log management
│   ├── 📄 error_handler.py           ⏳ (Phase 2) Error handling
│   ├── 📄 extractor.py               Separate subsystem
│   ├── 📄 fraud_engine.py            Separate subsystem
│   └── 📄 ... (other modules)
│
├── 📁 output/                        Output files
│   ├── 📄 scan_results.json          ⏳ Latest scan results
│   ├── 📄 scan_results.csv           ⏳ Latest scan results
│   ├── 📄 batch6_scan_results.csv    Existing batch results
│   ├── 📁 logs/                      ⏳ Daily log files
│   │   ├── 📄 scan_2026_04_18.log
│   │   └── 📄 scan_2026_04_17.log
│   └── 📁 exports/                   ⏳ Batch exports
│       ├── 📄 batch_001_results.json
│       └── 📄 batch_002_results.json
│
├── 📁 specs/                         Specification documents
│   └── 📁 001-document-scanner-backend/
│       ├── 📄 spec.md                ✓ Feature specification
│       └── 📄 plan.md                ✓ Implementation plan
│
├── 📁 tests/                         ⏳ Unit tests
│   ├── 📄 __init__.py
│   ├── 📄 test_scanner.py            ⏳ Backend tests
│   └── 📄 test_gui.py                ⏳ Frontend tests
│
├── 📁 weights/                       Pretrained models
│   ├── 📄 best_model.pth
│   └── 📁 arabic_ocr/                OCR weights
│
├── 📁 Reports/                       Training data
│   └── 📁 Batch6/
│
├── 📁 KHATT_data/                    Arabic text data
│   ├── 📁 train/
│   └── 📁 validation/
│
└── 📁 templates/                     Web templates
    └── 📄 index.html                 (Future web frontend)
```

### Key Directories

**Root Level:**
- `scan_new.py`: Backend scanner (Phase 1)
- `gui.py`: Frontend GUI (Phase 1)
- `model.py`: Model training (separate subsystem)
- `requirements.txt`: All dependencies

**src/ Directory:**
- Backend modules for data extraction
- Error handling (Phase 2)
- Output writing (Phase 2)

**output/ Directory:**
- `scan_results.json`: Latest scan results (Phase 2)
- `scan_results.csv`: Latest scan results (Phase 2)
- `logs/`: Daily log files (Phase 2)
- `exports/`: Batch export files (Phase 2)

**specs/ Directory:**
- Feature specifications (Phase 1)
- Implementation plans (Phase 1)
- Use case documentation (Phase 1)

**tests/ Directory:**
- Unit tests for backend (Phase 2)
- Unit tests for GUI (Phase 2)
- Integration tests (Phase 2)

---

## Testing Strategy

### Phase 1 Testing (Completed)

#### Manual Testing

**Test Scenario 1: Valid JPEG Image**
- ✓ Upload: `Reports/Real/insurance_document.jpg`
- ✓ Scan: Image analyzed, metadata extracted
- ✓ Result: Dimensions, color mode, file size displayed

**Test Scenario 2: PNG Image**
- ✓ Upload: Valid PNG image
- ✓ Scan: Successfully analyzed
- ✓ Result: Correct metadata

**Test Scenario 3:** Error - File Not Found**
- ✓ Load non-existent file
- ✓ Result: Error result returned
- ✓ Display: "File not found" message

**Test Scenario 4: Error - Invalid Format**
- ✓ Try to load .pdf file
- ✓ Result: Error result returned
- ✓ Display: "Invalid format" message

**Test Scenario 5: GUI Responsiveness**
- ✓ Scan completes in <200ms
- ✓ GUI remains responsive during scan
- ✓ Results display updates immediately

### Phase 2 Testing (To Be Implemented)

#### Unit Tests

**Backend Tests (`test_scanner.py`):**
```python
def test_load_valid_image():
    """Test loading valid image"""
    
def test_load_invalid_format():
    """Test loading invalid format"""
    
def test_load_nonexistent_file():
    """Test loading non-existent file"""
    
def test_scan_valid_image():
    """Test scanning valid image"""
    
def test_scan_result_fields():
    """Test all result fields populated"""
    
def test_result_to_dict():
    """Test result conversion to dict"""
    
def test_result_to_string():
    """Test result conversion to string"""
```

**Frontend Tests (`test_gui.py`):**
```python
def test_gui_initialization():
    """Test GUI initializes"""
    
def test_file_upload_button():
    """Test upload button works"""
    
def test_scan_button_enabled_after_load():
    """Test scan button enables after file load"""
    
def test_results_display():
    """Test results display correctly"""
    
def test_error_display():
    """Test error message display"""
    
def test_threading():
    """Test background threading works"""
```

#### Integration Tests

```python
def test_end_to_end_scan():
    """Test complete scan workflow"""
    
def test_error_recovery():
    """Test application recovers from errors"""
```

#### Performance Tests

- Scan time: Target <150ms per image
- GUI startup: Target <500ms
- Memory usage: Monitor during long sessions
- Peak memory: Max 200MB

---

## Deployment & Launch

### Pre-Launch Checklist

#### Code Quality
- [ ] No syntax errors
- [ ] Passes linting (flake8)
- [ ] Passes type checking (mypy)
- [ ] Code formatted (black)
- [ ] Docstrings complete

#### Testing
- [ ] All unit tests pass
- [ ] All integration tests pass
- [ ] Manual testing complete
- [ ] Error scenarios tested

#### Documentation
- [ ] README updated
- [ ] Docstrings complete
- [ ] API documented
- [ ] Architecture documented

#### Performance
- [ ] Scan time <150ms
- [ ] GUI startup <500ms
- [ ] Memory usage acceptable
- [ ] No memory leaks

#### Security
- [ ] No hardcoded credentials
- [ ] File paths validated
- [ ] Input sanitized
- [ ] Errors don't leak sensitive info

#### Deployment
- [ ] requirements.txt updated
- [ ] Dependencies tested
- [ ] Executable tested
- [ ] Launch script created

### Launch Commands

**Test the application:**
```bash
# Test backend scanner
python scan_new.py

# Launch GUI
python gui.py
```

### Rollback Plan

If issues found after launch:
1. Revert to previous branch
2. Fix issue
3. Re-test
4. Re-launch

---

## Known Issues & Limitations

### Phase 1 Known Limitations

1. **Image Format Support**
   - PIL/Pillow required for image analysis
   - If PIL not installed, graceful fallback to basic analysis
   - Animated GIFs show first frame only

2. **File Size Limitations**
   - No maximum file size enforced (future: 50MB limit)
   - Very large files (~100MB+) may be slow
   - No streaming for video files

3. **Metadata Extraction**
   - EXIF data not extracted (future enhancement)
   - ICC color profiles not detected
   - Compression info not available

4. **GUI Limitations**
   - No drag-and-drop (future enhancement)
   - No batch upload (Phase 2)
   - No scan history (Phase 2)
   - Single scan at a time

5. **Logging**
   - Basic logging only (console + rotating file)
   - No centralized log aggregation (future)
   - No structured logging format (Phase 2)

6. **Error Handling**
   - Generic error messages (Phase 2 will improve)
   - No retry mechanism (future)
   - No auto-recovery

### Phase 2 Improvements

- [ ] Add maximum file size validation
- [ ] Add scan history database
- [ ] Add batch processing
- [ ] Add drag-and-drop
- [ ] Add structured logging
- [ ] Add advanced error handling
- [ ] Add EXIF data extraction
- [ ] Add performance optimization

### Performance Baseline

| Operation | Time | Status |
|-----------|------|--------|
| Load image (PIL) | 50ms | ✓ Acceptable |
| Analyze metadata | 50ms | ✓ Acceptable |
| Display results | 50ms | ✓ Acceptable |
| Total scan | ~150ms | ✓ Acceptable |
| GUI startup | 300-500ms | ✓ Acceptable |
| File dialog | User time | ~ Variable |

---

## Conclusion

The Document Scanner Backend & Frontend provides a solid foundation for insurance document scanning. Phase 1 (backend + GUI) is complete and tested. Phase 2 will add persistence and error handling. Future phases will add OCR and advanced features.

**Next Steps:**
1. Review and approve specifications
2. Begin Phase 2 development (if approved)
3. Create tasks.md for Phase 2
4. Start implementation

---

**Document Version:** 1.0  
**Created:** April 2026  
**Status:** Ready for Phase 1 Completion  
**Approvals:** [Pending]  
