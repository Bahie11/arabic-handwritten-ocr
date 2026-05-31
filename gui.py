"""
gui.py - Image Scanner GUI
===========================

Simple, clean GUI for image scanning.
Delegates ALL processing to scan.py
Handles ONLY user interaction and display.

Usage:
    python gui.py
"""

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
import threading
from pathlib import Path
import sys
import os
import json

# Import the backend scanner
from scan import Scanner

# ─────────────────────────────────────────────────────────────────────────────
# GUI Application
# ─────────────────────────────────────────────────────────────────────────────

class ScannerGUI:
    """
    Clean, simple GUI application for image scanning.
    
    All processing delegated to scan_new.py Scanner class.
    GUI only handles:
      - User interaction
      - File selection
      - Display of results
    """
    
    def __init__(self, root):
        """Initialize GUI."""
        self.root = root
        self.root.title("Image Scanner")
        self.root.geometry("800x600")
        self.root.resizable(True, True)
        
        # Initialize scanner backend
        self.scanner = Scanner()
        self.selected_file = None
        self.is_scanning = False
        
        # Build UI
        self._build_ui()
    
    def _build_ui(self):
        """Build the user interface."""
        
        # Main container
        main_frame = tk.Frame(self.root, bg="#f0f0f0")
        main_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # ─── Header ──────────────────────────────────────────────────────────
        header_frame = tk.Frame(main_frame, bg="#333", height=60)
        header_frame.pack(fill=tk.X, pady=(0, 15))
        header_frame.pack_propagate(False)
        
        title_label = tk.Label(
            header_frame,
            text="📸 Image Scanner",
            font=("Arial", 20, "bold"),
            bg="#333",
            fg="white"
        )
        title_label.pack(pady=10)
        
        # ─── File Selection Section ──────────────────────────────────────────
        file_frame = tk.Frame(main_frame, bg="white", relief=tk.RAISED, bd=2)
        file_frame.pack(fill=tk.X, pady=(0, 10))
        
        tk.Label(
            file_frame,
            text="Step 1: Select Image",
            font=("Arial", 12, "bold"),
            bg="white"
        ).pack(anchor=tk.W, padx=10, pady=(10, 5))
        
        button_frame = tk.Frame(file_frame, bg="white")
        button_frame.pack(fill=tk.X, padx=10, pady=(0, 10))
        
        self.upload_btn = tk.Button(
            button_frame,
            text="📁 Upload Image",
            command=self._on_upload_clicked,
            font=("Arial", 11, "bold"),
            bg="#0066cc",
            fg="white",
            padx=20,
            pady=10,
            cursor="hand2"
        )
        self.upload_btn.pack(side=tk.LEFT, padx=(0, 10))
        
        self.file_label = tk.Label(
            button_frame,
            text="No file selected",
            font=("Arial", 10),
            bg="white",
            fg="#999"
        )
        self.file_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # ─── Scan Button ────────────────────────────────────────────────────
        scan_frame = tk.Frame(main_frame, bg="white", relief=tk.RAISED, bd=2)
        scan_frame.pack(fill=tk.X, pady=(0, 10))
        
        tk.Label(
            scan_frame,
            text="Step 2: Scan",
            font=("Arial", 12, "bold"),
            bg="white"
        ).pack(anchor=tk.W, padx=10, pady=(10, 5))
        
        self.scan_btn = tk.Button(
            scan_frame,
            text="🔍 Start Scan",
            command=self._on_scan_clicked,
            font=("Arial", 11, "bold"),
            bg="#00aa00",
            fg="white",
            padx=20,
            pady=10,
            cursor="hand2",
            state=tk.DISABLED
        )
        self.scan_btn.pack(side=tk.LEFT, padx=10, pady=10)
        
        self.status_label = tk.Label(
            scan_frame,
            text="Ready",
            font=("Arial", 10),
            bg="white",
            fg="#999"
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)
        
        # ─── Results Display ─────────────────────────────────────────────────
        results_frame = tk.Frame(main_frame, bg="white", relief=tk.RAISED, bd=2)
        results_frame.pack(fill=tk.BOTH, expand=True)
        
        tk.Label(
            results_frame,
            text="Step 3: Results",
            font=("Arial", 12, "bold"),
            bg="white"
        ).pack(anchor=tk.W, padx=10, pady=(10, 5))
        
        # Text display for results
        self.results_text = scrolledtext.ScrolledText(
            results_frame,
            font=("Courier", 10),
            bg="#f5f5f5",
            fg="#333",
            height=15,
            state=tk.DISABLED
        )
        self.results_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        
        # ─── Footer ──────────────────────────────────────────────────────────
        footer_frame = tk.Frame(main_frame, bg="white")
        footer_frame.pack(fill=tk.X, pady=(10, 0))
        
        tk.Label(
            footer_frame,
            text="Backend: scan.py | Processing: OCR + Field Extraction",
            font=("Arial", 9),
            bg="white",
            fg="#999"
        ).pack(anchor=tk.W)
    
    def _on_upload_clicked(self):
        """Handle upload button click."""
        
        # Open file dialog
        file_path = filedialog.askopenfilename(
            title="Select an Image",
            filetypes=[
                ("Image Files", "*.jpg *.jpeg *.png *.bmp *.gif *.tiff *.webp"),
                ("All Files", "*.*")
            ]
        )
        
        if not file_path:
            return  # User cancelled
        
        # Update UI
        self.selected_file = file_path
        filename = Path(file_path).name
        self.file_label.config(text=f"✓ {filename}", fg="#000")
        self.scan_btn.config(state=tk.NORMAL)
        
        # Clear previous results
        self._set_results("Waiting to scan...")
        self.status_label.config(text="File selected. Click 'Start Scan' to continue.", fg="#0066cc")
    
    def _on_scan_clicked(self):
        """Handle scan button click."""
        
        if not self.selected_file:
            messagebox.showerror("Error", "No file selected")
            return
        
        # Disable scan button during processing
        self.scan_btn.config(state=tk.DISABLED)
        self.status_label.config(text="Scanning...", fg="#ff9900")
        self._set_results("🔄 Processing image...")
        
        # Run scan in background thread to keep GUI responsive
        thread = threading.Thread(target=self._run_scan)
        thread.start()
    
    def _run_scan(self):
        """Run scan in background thread."""
        
        try:
            # Start scan with image path (scan.py handles everything)
            result = self.scanner.start_scan(self.selected_file)
            
            # Update UI on main thread with results
            self.root.after(0, self._show_results, result)
        
        except Exception as e:
            # Update UI on main thread with error
            self.root.after(0, self._show_error, str(e))
    
    def _show_results(self, result):
        """Display scan results (called on main thread)."""
        
        # Format results as readable text
        data = result.data if hasattr(result, 'data') else result.to_dict().get('data', {})
        
        formatted_lines = [
            "✓ SCAN COMPLETE - RESULTS:",
            "=" * 60,
            ""
        ]
        
        # Format data gracefully
        for key, value in data.items():
            if value:  # Only show non-empty values
                # Convert snake_case to Title Case
                display_key = key.replace('_', ' ').title()
                formatted_lines.append(f"{display_key}: {value}")
        
        formatted_text = "\n".join(formatted_lines)
        
        # Update results display
        self._set_results(formatted_text)
        
        # Update status
        self.status_label.config(
            text="✓ Scan complete",
            fg="#00aa00"
        )
        
        # Re-enable scan button
        self.scan_btn.config(state=tk.NORMAL)
    
    def _show_error(self, error_message):
        """Display error message."""
        
        self._set_results(f"❌ Error\n\n{error_message}")
        self.status_label.config(text="Error occurred", fg="#cc0000")
        self.scan_btn.config(state=tk.NORMAL)
    
    def _set_results(self, text):
        """Update results display."""
        
        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete(1.0, tk.END)
        self.results_text.insert(tk.END, text)
        self.results_text.config(state=tk.DISABLED)
        self.results_text.see(tk.END)  # Scroll to bottom


# ─────────────────────────────────────────────────────────────────────────────
# Main Entry Point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    root = tk.Tk()
    app = ScannerGUI(root)
    root.mainloop()
