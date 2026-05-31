"""
scan.py - Backend Scanning Engine
==================================

Fully standalone scanning engine for image analysis.
No GUI code. No external dependencies for core logic.

Provides a Scanner class with clean, testable interface:
  - load_image(file_path)
  - start_scan()
  - get_results()
"""

import os
import sys
import logging
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, Dict, Any
from datetime import datetime

# Try to use PIL for image analysis (optional, fallback to basic file analysis)
try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ─────────────────────────────────────────────────────────────────────────────
# Logging Configuration
# ─────────────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Result Data Structure
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ScanResult:
    """Structured result from image scan."""
    
    filename: str                    # Name of the scanned file
    status: str                      # "success" or "error"
    error_message: Optional[str]     # Error details if failed
    file_size_bytes: int            # File size
    file_format: str                # File format (jpg, png, etc)
    image_width: Optional[int]      # Image width in pixels
    image_height: Optional[int]     # Image height in pixels
    image_mode: Optional[str]       # Color mode (RGB, RGBA, etc)
    is_readable: bool               # Can file be opened/analyzed
    analysis_time_ms: float         # Time taken to scan
    scanned_at: str                 # ISO timestamp
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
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
    
    def to_formatted_string(self) -> str:
        """Convert to formatted display string."""
        lines = [
            f"📄 Filename: {self.filename}",
            f"✓ Status: {self.status}",
            f"📦 File Size: {self.file_size_bytes / 1024:.1f} KB",
            f"🎨 Format: {self.file_format}",
        ]
        
        if self.image_width and self.image_height:
            lines.append(f"📐 Dimensions: {self.image_width}x{self.image_height} px")
        
        if self.image_mode:
            lines.append(f"🌈 Color Mode: {self.image_mode}")
        
        lines.extend([
            f"✓ Readable: {'Yes' if self.is_readable else 'No'}",
            f"⏱ Scan Time: {self.analysis_time_ms:.1f}ms",
            f"🕐 Scanned: {self.scanned_at}",
        ])
        
        if self.error_message:
            lines.append(f"❌ Error: {self.error_message}")
        
        return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Scanner Class - Core Backend
# ─────────────────────────────────────────────────────────────────────────────

class Scanner:
    """
    Standalone image scanning engine.
    
    Analyzes image files without any GUI dependencies.
    Clean, testable interface for image analysis.
    """
    
    def __init__(self):
        """Initialize scanner."""
        self.logger = logging.getLogger(f"{__name__}.Scanner")
        self.image_path: Optional[str] = None
        self.result: Optional[ScanResult] = None
        self.logger.info("Scanner initialized")
    
    def load_image(self, file_path: str) -> bool:
        """
        Load an image file.
        
        Args:
            file_path: Path to the image file
        
        Returns:
            True if file exists and is readable, False otherwise
        """
        file_path = str(file_path).strip()
        self.logger.info(f"Loading image: {file_path}")
        
        # Check if file exists
        if not os.path.isfile(file_path):
            self.logger.error(f"File not found: {file_path}")
            return False
        
        # Check if it's an image extension
        valid_extensions = {'.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tiff', '.webp'}
        file_ext = Path(file_path).suffix.lower()
        
        if file_ext not in valid_extensions:
            self.logger.error(f"Invalid file format: {file_ext}. Supported: {valid_extensions}")
            return False
        
        self.image_path = file_path
        self.logger.info(f"Image loaded successfully: {file_path}")
        return True
    
    def start_scan(self) -> bool:
        """
        Scan the loaded image.
        
        Returns:
            True if scan successful, False otherwise
        """
        if not self.image_path:
            self.logger.error("No image loaded. Call load_image() first.")
            self.result = self._create_error_result("No image loaded")
            return False
        
        self.logger.info(f"Starting scan: {self.image_path}")
        start_time = datetime.now()
        
        try:
            # Get file info
            filename = os.path.basename(self.image_path)
            file_size = os.path.getsize(self.image_path)
            file_format = Path(self.image_path).suffix.lower().strip('.')
            
            # Try to analyze with PIL
            width, height, color_mode = None, None, None
            is_readable = False
            error_msg = None
            
            if HAS_PIL:
                try:
                    img = Image.open(self.image_path)
                    width = img.width
                    height = img.height
                    color_mode = img.mode
                    is_readable = True
                    self.logger.info(f"Image analyzed: {width}x{height}, {color_mode}")
                except Exception as e:
                    self.logger.warning(f"PIL analysis failed: {str(e)}")
                    error_msg = str(e)
            else:
                # Fallback: just check if file is readable
                try:
                    with open(self.image_path, 'rb') as f:
                        data = f.read(4)
                        is_readable = len(data) > 0
                    self.logger.info("File is readable (PIL not available)")
                except Exception as e:
                    self.logger.warning(f"File read failed: {str(e)}")
                    error_msg = str(e)
            
            # Calculate elapsed time
            elapsed_ms = (datetime.now() - start_time).total_seconds() * 1000
            
            # Create result
            self.result = ScanResult(
                filename=filename,
                status="success" if is_readable else "partial",
                error_message=error_msg,
                file_size_bytes=file_size,
                file_format=file_format,
                image_width=width,
                image_height=height,
                image_mode=color_mode,
                is_readable=is_readable,
                analysis_time_ms=elapsed_ms,
                scanned_at=datetime.now().isoformat(timespec='seconds'),
            )
            
            self.logger.info("Scan completed successfully")
            return True
            
        except Exception as e:
            self.logger.error(f"Scan failed: {str(e)}", exc_info=True)
            self.result = self._create_error_result(str(e))
            return False
    
    def get_results(self) -> Optional[ScanResult]:
        """
        Get scan results.
        
        Returns:
            ScanResult object or None if no scan has been run
        """
        return self.result
    
    def _create_error_result(self, error: str) -> ScanResult:
        """Create an error result."""
        return ScanResult(
            filename=os.path.basename(self.image_path) if self.image_path else "unknown",
            status="error",
            error_message=error,
            file_size_bytes=0,
            file_format="unknown",
            image_width=None,
            image_height=None,
            image_mode=None,
            is_readable=False,
            analysis_time_ms=0,
            scanned_at=datetime.now().isoformat(timespec='seconds'),
        )


# ─────────────────────────────────────────────────────────────────────────────
# CLI Test Block
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: python scan.py <image_path>")
        sys.exit(1)
    
    image_path = sys.argv[1]
    
    print("\n" + "="*70)
    print("IMAGE SCANNER")
    print("="*70)
    
    scanner = Scanner()
    
    # Load image
    if not scanner.load_image(image_path):
        print(f"❌ Failed to load image: {image_path}")
        sys.exit(1)
    
    # Scan image
    if not scanner.start_scan():
        print("❌ Scan failed")
        result = scanner.get_results()
        if result:
            print(result.to_formatted_string())
        sys.exit(1)
    
    # Display results
    result = scanner.get_results()
    if result:
        print(result.to_formatted_string())
        print("\n" + "-"*70)
        print("Raw Dictionary:")
        print("-"*70)
        import json
        print(json.dumps(result.to_dict(), indent=2))
    
    print("="*70 + "\n")
