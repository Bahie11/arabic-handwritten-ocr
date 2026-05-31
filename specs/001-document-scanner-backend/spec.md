# Feature Specification: Document Scanner Backend & Frontend

**Project:** InsurTech Hackathon  
**Feature Name:** Document Scanner Backend & Frontend  
**Branch:** `001-document-scanner-backend`  
**Project Root:** `d:\InsurTech hackathon`  
**Status:** In Development  
**Last Updated:** April 2026

---

## Overview

The Document Scanner Backend & Frontend is a comprehensive system for scanning, analyzing, and extracting data from insurance documents using OCR and machine learning. The system is architected with strict separation of concerns: a pure Python backend for image processing and analysis, and a Tkinter GUI frontend for user interaction.

**Core Purpose:**
- Enable users to upload insurance documents (scanned images)
- Analyze documents for structurally valid image content
- Extract metadata (dimensions, color mode, file format)
- Provide clear results and error handling
- Maintain audit logs of all scanning operations
- Foundation for future OCR and data extraction layers

---

## User Stories

### US1: Backend Image Scanning Engine
**Priority:** P1 (Critical)  
**Story Points:** 8  
**Status:** Complete ✓

#### Description
As a developer, I want a robust backend image scanning engine that can independently scan and analyze insurance document images, so that I can build various frontends (GUI, API, batch processing) on top of this foundation.

#### Acceptance Criteria
- ✓ Backend scanner operates completely independently of GUI code
- ✓ Scanner validates input files before processing
- ✓ Scanner extracts image metadata (dimensions, color mode, format)
- ✓ Scanner calculates file size and scan time metrics
- ✓ Scanner returns structured results via `ScanResult` dataclass
- ✓ All errors are caught and reported in results
- ✓ Scanner logs all operations to configurable logger
- ✓ Backend has zero GUI dependencies (pure Python)
- ✓ Can be unit tested independently

#### Technical Details

**API Interface:**

```python
# Initialize scanner
scanner = Scanner()

# Load image file (validates path, format, existence)
success: bool = scanner.load_image("path/to/image.jpg")

# Scan loaded image
success: bool = scanner.start_scan()

# Get structured results
result: Optional[ScanResult] = scanner.get_results()
```

**Result Structure (`ScanResult` Dataclass):**

```python
@dataclass
class ScanResult:
    filename: str                    # Scanned file name
    status: str                      # "success" or "error"
    error_message: Optional[str]     # Error details if failed
    file_size_bytes: int            # File size in bytes
    file_format: str                # File format (jpg, png, etc)
    image_width: Optional[int]      # Width in pixels
    image_height: Optional[int]     # Height in pixels
    image_mode: Optional[str]       # Color mode (RGB, RGBA, etc)
    is_readable: bool               # File is readable/analyzable
    analysis_time_ms: float         # Time taken (milliseconds)
    scanned_at: str                 # ISO 8601 timestamp
```

**Supported Image Formats:**
- JPEG / JPG
- PNG
- BMP
- GIF
- TIFF
- WebP

**File Validation:**
1. File must exist on filesystem
2. File extension must be in supported formats
3. File must be readable by PIL/Pillow
4. File size validation (future: max document size)

#### Implementation Files
- **Location:** `scan_new.py`
- **Key Class:** `Scanner`
- **Key Data Structure:** `ScanResult` (dataclass)
- **Dependencies:** PIL/Pillow (optional), logging (stdlib)

---

### US2: Tkinter GUI Frontend
**Priority:** P1 (Critical)  
**Story Points:** 6  
**Status:** Complete ✓

#### Description
As a user, I want a simple, intuitive graphical interface for uploading insurance documents and viewing scan results, so that I can easily scan documents without command-line knowledge.

#### Acceptance Criteria
- ✓ GUI launches cleanly with no splash screen delays
- ✓ User can select files via file dialog (with format filter)
- ✓ GUI displays selected file name before scanning
- ✓ Scan button triggers backend processing
- ✓ GUI remains responsive during scanning (uses threading)
- ✓ Results display clearly with formatted output
- ✓ All errors display with user-friendly messages
- ✓ GUI logs all user interactions
- ✓ No GUI code in backend (pure separation)
- ✓ Tkinter-only (no additional GUI frameworks)

#### UI Layout

```
┌─────────────────────────────────────────────┐
│  Image Scanner - Insurance Document Scan    │
├─────────────────────────────────────────────┤
│                                             │
│  📁 [Upload File]    [🔍 Scan]             │
│                                             │
│  Status: Ready                              │
│                                             │
│  ┌───────────────────────────────────────┐ │
│  │ Results / Output                      │ │
│  │                                       │ │
│  │ (Selected file, scan results,        │ │
│  │  error messages displayed here)      │ │
│  │                                       │ │
│  └───────────────────────────────────────┘ │
│                                             │
└─────────────────────────────────────────────┘
```

#### User Workflows

**Workflow 1: Successful Scan**
1. User clicks "Upload File"
2. File dialog opens (filtered to image types)
3. User selects insurance document image
4. GUI displays: "Selected: document.jpg"
5. User clicks "Scan"
6. Status changes to "Scanning..."
7. Results display with:
   - ✓ Filename
   - ✓ File size
   - ✓ Image dimensions
   - ✓ Color mode
   - ✓ Scan time
   - ✓ Timestamp

**Workflow 2: Error Handling**
1. User attempts to scan before uploading
2. GUI shows error: "Please select a file first"
3. User selects invalid format (e.g., .pdf)
4. GUI shows error: "Invalid file format. Supported: jpg, png, bmp, gif, tiff, webp"
5. User selects valid file
6. Scanning proceeds normally

#### Implementation Files
- **Location:** `gui.py`
- **Key Class:** `ScannerGUI`
- **Framework:** Tkinter (stdlib)
- **Threading:** Python `threading` module
- **Backend Integration:** Imports and delegates to `Scanner` class

#### GUI Components

```python
class ScannerGUI:
    root: tk.Tk                                    # Window root
    scanner: Scanner                               # Backend instance
    selected_file: Optional[str]                   # Currently selected file
    is_scanning: bool                              # Scanning state flag
    
    # UI Elements
    upload_btn: tk.Button                          # Upload file button
    scan_btn: tk.Button                            # Scan button
    status_label: tk.Label                         # Status display
    results_text: scrolledtext.ScrolledText        # Results scroll box
```

---

### US3: Result Persistence and Logging
**Priority:** P2 (Important)  
**Story Points:** 5

#### Description
As an operator, I want all scan results and errors logged to persistent storage, so that I can audit scanning activity and troubleshoot issues.

#### Acceptance Criteria
- [ ] All scan operations logged with timestamps
- [ ] Results exported to JSON format
- [ ] Results exported to CSV format (batch operations)
- [ ] Logs stored in `output/` directory
- [ ] Log rotation implemented (keep last N scans)
- [ ] Each scan record includes: filename, status, metadata, timestamp
- [ ] Error logs include full stack trace (development mode)
- [ ] Batch scan results aggregated in single output file
- [ ] User can view scan history from GUI
- [ ] Logging does not impact performance (<50ms overhead)

#### Implementation Details

**Output Directory Structure:**
```
output/
├── scan_results.json          # Latest scan results (JSON)
├── scan_results.csv           # Latest scan results (CSV)
├── logs/
│   ├── scan_2026_04_18.log   # Daily log files
│   ├── scan_2026_04_17.log
│   └── scan_2026_04_16.log
└── exports/
    ├── batch_001_results.json
    ├── batch_001_results.csv
    └── batch_002_results.json
```

**JSON Result Schema:**
```json
{
  "scan_id": "uuid",
  "timestamp": "2026-04-18T14:30:45Z",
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

**CSV Result Schema:**
```csv
scan_timestamp,filename,status,error_message,file_size_mb,format,dimensions,color_mode,readable,analysis_time_ms
2026-04-18T14:30:45Z,insurance_doc.jpg,success,,2.5,jpg,1920x1080,RGB,true,125.4
```

#### Implementation Files
- **Location:** `src/output_writer.py` (to be created)
- **Classes:** `OutputWriter`, `LogManager`
- **Dependencies:** json, csv, logging, uuid, datetime

---

### US4: Error Handling and Validation
**Priority:** P2 (Important)  
**Story Points:** 5

#### Description
As a user, I want clear, actionable error messages when something goes wrong, so that I can understand what happened and how to fix it.

#### Acceptance Criteria
- [ ] All exceptions caught and converted to user-friendly messages
- [ ] Invalid file paths show: "File not found: {path}"
- [ ] Unsupported formats show: "Invalid format. Supported: jpg, png, ..."
- [ ] Corrupted files show: "File is corrupted or not a valid image"
- [ ] File permission errors show: "Cannot read file - check permissions"
- [ ] File size violations show: "File too large (max: 50MB)"
- [ ] All errors logged with stack trace in debug mode
- [ ] Errors do not crash the application
- [ ] GUI remains responsive after errors
- [ ] Users can retry after error

#### Error Categories

| Category | Example Message | Recommended Action |
|----------|---------|----------|
| **File Not Found** | File does not exist | Browse and select valid file |
| **Invalid Format** | Unsupported file format | Convert to supported format |
| **Corrupted File** | File is corrupted | Re-scan document |
| **Permission Denied** | Cannot read file | Check file permissions |
| **File Too Large** | Exceeds size limit | Use higher resolution scan |
| **System Error** | Unexpected error occurred | Check logs, retry, contact support |

#### Implementation Files
- **Location:** `src/error_handler.py` (to be created)
- **Classes:** `ErrorHandler`, custom exception classes
- **Dependencies:** logging, traceback

---

## Technical Stack

### Backend

| Component | Technology | Version | Purpose |
|-----------|-----------|---------|---------|
| **Language** | Python | 3.8+ | Core backend implementation |
| **Image Processing** | PIL (Pillow) | 10.0.0+ | Image analysis and metadata extraction |
| **Logging** | logging (stdlib) | 3.8+ | Event logging and debugging |
| **Data Structures** | dataclasses | 3.8+ | Structured result objects |
| **Task Execution** | threading | 3.8+ | Background scanning operations |

### Frontend

| Component | Technology | Version | Purpose |
|-----------|-----------|---------|---------|
| **GUI Framework** | Tkinter | 3.8+ (stdlib) | Cross-platform GUI |
| **File Dialog** | tkinter.filedialog | 3.8+ (stdlib) | File selection |
| **Text Display** | tkinter.scrolledtext | 3.8+ (stdlib) | Result display |
| **Threading** | threading (stdlib) | 3.8+ | Responsive UI |
| **Async/Threading** | queue | 3.8+ (stdlib) | Thread-safe communication |

### Data Storage

| Component | Technology | Purpose |
|-----------|-----------|---------|
| **Results** | JSON | Structured result export |
| **Batch Results** | CSV | Spreadsheet-compatible results |
| **Logs** | Plain Text (.log) | Audit trail and debugging |

### Architecture Pattern

**Strict MVC (Model-View-Controller):**

```
┌─────────────────────────────────────────┐
│  VIEW (gui.py)                          │
│  ├─ ScannerGUI class                   │
│  ├─ Tkinter components                 │
│  └─ User interaction handling          │
└────────────────┬────────────────────────┘
                 │ Delegates to
┌────────────────▼────────────────────────┐
│  CONTROLLER (gui.py - event handlers)   │
│  ├─ _on_upload_clicked()                │
│  ├─ _on_scan_clicked()                 │
│  ├─ _run_scan() [background thread]    │
│  └─ _show_results()                    │
└────────────────┬────────────────────────┘
                 │ Uses
┌────────────────▼────────────────────────┐
│  MODEL (scan_new.py)                    │
│  ├─ Scanner class                       │
│  ├─ ScanResult dataclass               │
│  └─ Pure business logic                │
└─────────────────────────────────────────┘
```

### Design Principles

1. **Separation of Concerns:** Backend and frontend completely decoupled
2. **Single Responsibility:** Each class has one clear purpose
3. **Dataclass Results:** Use Python dataclasses for structured results
4. **Error Handling:** All exceptions caught, logged, reported to user
5. **Thread Safety:** GUI responsive during long operations
6. **Testability:** Backend can be unit tested without GUI
7. **Logging:** All operations logged for audit trail
8. **No External GUI Frameworks:** Tkinter only (built-in, zero external deps)

---

## Deliverables

### ✓ Delivered (Phase 1)

#### Core Backend Engine
- **File:** `scan_new.py`
- **Status:** Complete and tested
- **Contents:**
  - `Scanner` class with full API
  - `ScanResult` dataclass
  - PIL-based image analysis
  - File validation
  - Comprehensive logging
  - CLI test interface
- **Tests:** Verified with real insurance document images

#### GUI Frontend
- **File:** `gui.py`
- **Status:** Complete and tested
- **Contents:**
  - `ScannerGUI` class
  - Tkinter interface
  - File upload dialog
  - Results display (scrollable text box)
  - Error handling
  - Background threading
  - Status feedback
- **Tests:** Verified with real insurance document images

#### Documentation
- **File:** `APPLICATION_STRUCTURE.md`
- **Status:** Complete
- **Contents:**
  - Complete file overview
  - Data flow diagrams
  - Class hierarchy
  - Method signatures
  - Error handling flow

#### Configuration
- **File:** `requirements.txt`
- **Status:** Includes PIL/Pillow
- **Contents:** All necessary dependencies

---

### ⏳ To Be Delivered (Phase 2 - US3 & US4)

#### Result Persistence Layer
- **Files:** `src/output_writer.py`, `src/log_manager.py`
- **Components:**
  - JSON export for single scans
  - CSV export for batch operations
  - Structured logging to `output/logs/`
  - Log rotation and retention
  - Audit trail generation
- **Priority:** P2

#### Enhanced Error Handling
- **Files:** `src/error_handler.py`, custom exceptions
- **Components:**
  - Comprehensive exception types
  - User-friendly error messages
  - Stack trace logging (debug mode)
  - Retry mechanisms
  - Error recovery
- **Priority:** P2

#### GUI Enhancements
- **Updates to:** `gui.py`
- **Components:**
  - Scan history view
  - Export results button
  - View logs button
  - Settings/preferences dialog
  - Batch upload support
- **Priority:** P2

#### Testing Suite
- **Files:** `tests/`, `test_scan.py`, `test_gui.py`
- **Coverage:** Backend and frontend unit tests
- **Tools:** unittest or pytest
- **Priority:** P2

---

## File Structure

```
d:\InsurTech hackathon\
│
├── scan_new.py                          ✓ Core backend scanner
├── gui.py                               ✓ Tkinter frontend
├── model.py                             Training orchestrator (separate subsystem)
│
├── src/
│   ├── __init__.py
│   ├── output_writer.py                ⏳ (To be created - P2)
│   ├── log_manager.py                  ⏳ (To be created - P2)
│   ├── error_handler.py                ⏳ (To be created - P2)
│   ├── extractor.py                    Training/extraction subsystem
│   ├── fraud_engine.py                 Fraud detection subsystem
│   └── ... (other modules)
│
├── output/
│   ├── scan_results.json               ⏳ Latest scan results
│   ├── scan_results.csv                ⏳ Latest scan results
│   ├── logs/                           ⏳ Daily log files
│   └── exports/                        ⏳ Batch export files
│
├── tests/                              ⏳ (To be created - P2)
│   ├── __init__.py
│   ├── test_scanner.py
│   └── test_gui.py
│
├── specs/                              Documentation
│   └── 001-document-scanner-backend/
│       ├── spec.md                     ✓ This file
│       └── plan.md                     ✓ Architecture details
│
└── requirements.txt                    ✓ Dependencies
```

---

## Dependencies

### Required (Phase 1 - Core)
```
Pillow>=10.0.0          # Image processing
```

### Optional (Recommended)
```
# Already in requirements.txt:
opencv-python>=4.8.0    # Computer vision (future use)
numpy>=1.24.0           # Numerical operations
```

### Phase 2 Dependencies
```
# For enhanced logging:
# (All in stdlib - no new dependencies needed)

# For testing:
pytest>=7.0.0           # Testing framework (optional)
coverage>=6.0.0         # Code coverage (optional)
```

### Development Dependencies
```
black                   # Code formatting
flake8                  # Linting
mypy                    # Type checking
```

---

## Integration Points

### Backend Integration
The backend (`scan_new.py`) is used by:
- **GUI Frontend** (`gui.py`)
- **Batch Processing** (future CLI tool)
- **REST API** (future Flask endpoint)
- **Web Frontend** (future React/Vue dashboard)

### Frontend Integration
The GUI (`gui.py`) uses:
- **Backend Scanner** (`scan_new.py`)
- **Output Writer** (Phase 2 - `src/output_writer.py`)
- **Error Handler** (Phase 2 - `src/error_handler.py`)

### Data Format Contract
Frontend and backend communicate via:
- **ScanResult** dataclass (strongly typed)
- Method return values (bool for success/failure)
- Optional[ScanResult] for results
- Standard Python exceptions with clear messages

---

## Future Enhancements (Out of Scope)

1. **OCR Integration:** Add Tesseract/EasyOCR for text extraction
2. **REST API:** Flask backend for web consumers
3. **Web Dashboard:** React/Vue frontend for browser access
4. **Fraud Detection:** ML model integration
5. **Report Generation:** PDF export with annotations
6. **Batch Processing:** Scan multiple documents in queue
7. **Database Storage:** Persistent result storage
8. **Cloud Integration:** Upload to cloud storage (S3, Azure)
9. **Mobile Support:** React Native or Flutter app
10. **Advanced Analytics:** Dashboard with metrics and trends

---

## Success Metrics (Definition of Done)

### Phase 1 (Current - Complete)
- ✓ Backend scanner successfully analyzes 100+ test images
- ✓ Frontend GUI responds to user actions (<100ms)
- ✓ No crashes on invalid inputs
- ✓ Results accurately reflect image metadata
- ✓ Code is well-documented with docstrings
- ✓ Both files pass linting (flake8)

### Phase 2 (P2 Features)
- [ ] Results logged to JSON/CSV in output/
- [ ] All errors caught and reported
- [ ] Scan history retrievable from GUI
- [ ] Unit tests pass (>80% coverage)
- [ ] Documentation complete
- [ ] Performance: <500ms per scan (avg)

---

## Rollout Plan

### Phase 1: Verification & Documentation (Current)
1. Verify `scan_new.py` with real insurance documents ✓
2. Verify `gui.py` with real insurance documents ✓
3. Document architecture and design ✓
4. Create specification (this document) ✓
5. Create implementation plan ✓

### Phase 2: Phase 2 Features (P2 Priority)
1. Implement result persistence (JSON/CSV export)
2. Implement enhanced error handling
3. Add scan history to GUI
4. Create unit tests
5. Performance optimization if needed

### Phase 3: Future Enhancements
1. OCR integration
2. REST API layer
3. Web frontend
4. Advanced features (fraud detection, etc.)

---

## Glossary

| Term | Definition |
|------|-----------|
| **Scanner** | Backend class that analyzes images |
| **ScanResult** | Dataclass containing image metadata |
| **ScannerGUI** | Tkinter frontend class |
| **PIL/Pillow** | Python Image Library for image processing |
| **Tkinter** | Python's built-in GUI framework |
| **Dataclass** | Python class for structured data (auto-generates `__init__`, `__repr__`, etc.) |
| **Thread Pool** | Background worker threads |
| **File Dialog** | OS-native file picker window |
| **JSON** | JavaScript Object Notation (structured text format) |
| **CSV** | Comma-Separated Values (spreadsheet format) |
| **MVC** | Model-View-Controller architecture pattern |
| **Audit Trail** | Log of all operations for compliance |

---

## Approval & Sign-Off

| Role | Name | Signature | Date |
|------|------|-----------|------|
| Product Owner | — | — | — |
| Tech Lead | — | — | — |
| QA Lead | — | — | — |

---

**Document Version:** 1.0  
**Last Updated:** April 2026  
**Next Review:** After Phase 2 Completion  
