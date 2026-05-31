"""
scanner_gui_example.py
----------------------
Complete working example of integrating scan.py backend with a GUI.

This example shows:
1. How to initialize the Scanner
2. How to handle scan button clicks  
3. How to display results
4. How to handle errors
5. How to manage state

Requirements:
    pip install PyQt5
    (easyocr and cv2 already in your environment)

Usage:
    python scanner_gui_example.py
"""

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QTextEdit, QFileDialog,
    QProgressBar, QMessageBox
)
from PyQt5.QtCore import Qt
from pathlib import Path
import json
import sys

# Import the Scanner backend
from scan import Scanner, ScanStatus

class MedicalFormScannerGUI(QMainWindow):
    """Example GUI application using Scanner backend."""
    
    def __init__(self):
        super().__init__()
        
        # Initialize backend
        self.scanner = Scanner(output_dir="gui_scan_results")
        
        # Setup UI
        self.init_ui()
        self.setWindowTitle("Medical Claim Form Scanner")
        self.setGeometry(100, 100, 700, 600)
    
    def init_ui(self):
        """Initialize the user interface."""
        
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout()
        
        # ─── Image Selection ─────────────────────────────────────────────────
        image_layout = QHBoxLayout()
        image_layout.addWidget(QLabel("Image File:"))
        self.image_path_field = QLineEdit()
        self.image_path_field.setReadOnly(True)
        image_layout.addWidget(self.image_path_field)
        
        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.clicked.connect(self.on_browse_clicked)
        image_layout.addWidget(self.browse_btn)
        
        layout.addLayout(image_layout)
        
        # ─── Scan Button ────────────────────────────────────────────────────
        self.scan_btn = QPushButton("🔍 Scan Image")
        self.scan_btn.setStyleSheet("QPushButton { font-size: 14px; padding: 10px; }")
        self.scan_btn.clicked.connect(self.on_scan_clicked)
        layout.addWidget(self.scan_btn)
        
        # ─── Status Label ───────────────────────────────────────────────────
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("QLabel { color: blue; font-weight: bold; }")
        layout.addWidget(self.status_label)
        
        # ─── Progress Bar ───────────────────────────────────────────────────
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        
        # ─── Form Fields ────────────────────────────────────────────────────
        layout.addWidget(QLabel("EXTRACTED DATA:"))
        
        form_layout = QVBoxLayout()
        
        # Patient Name
        form_layout.addWidget(QLabel("Patient Name:"))
        self.patient_name_field = QLineEdit()
        self.patient_name_field.setReadOnly(True)
        form_layout.addWidget(self.patient_name_field)
        
        # Date
        form_layout.addWidget(QLabel("Date:"))
        self.date_field = QLineEdit()
        self.date_field.setReadOnly(True)
        form_layout.addWidget(self.date_field)
        
        # Patient ID
        form_layout.addWidget(QLabel("Patient ID:"))
        self.patient_id_field = QLineEdit()
        self.patient_id_field.setReadOnly(True)
        form_layout.addWidget(self.patient_id_field)
        
        # Insurance ID
        form_layout.addWidget(QLabel("Insurance ID:"))
        self.insurance_id_field = QLineEdit()
        self.insurance_id_field.setReadOnly(True)
        form_layout.addWidget(self.insurance_id_field)
        
        # Provider
        form_layout.addWidget(QLabel("Provider/Hospital:"))
        self.provider_field = QLineEdit()
        self.provider_field.setReadOnly(True)
        form_layout.addWidget(self.provider_field)
        
        # Medications
        form_layout.addWidget(QLabel("Medications:"))
        self.medications_field = QLineEdit()
        self.medications_field.setReadOnly(True)
        form_layout.addWidget(self.medications_field)
        
        # Stamps/Signature
        form_layout.addWidget(QLabel("Signature/Stamp:"))
        self.stamp_field = QTextEdit()
        self.stamp_field.setReadOnly(True)
        self.stamp_field.setMaximumHeight(80)
        form_layout.addWidget(self.stamp_field)
        
        layout.addLayout(form_layout)
        
        # ─── Action Buttons ─────────────────────────────────────────────────
        button_layout = QHBoxLayout()
        
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.on_clear_clicked)
        button_layout.addWidget(self.clear_btn)
        
        self.save_btn = QPushButton("Save Results")
        self.save_btn.clicked.connect(self.on_save_clicked)
        button_layout.addWidget(self.save_btn)
        
        self.exit_btn = QPushButton("Exit")
        self.exit_btn.clicked.connect(self.close)
        button_layout.addWidget(self.exit_btn)
        
        layout.addLayout(button_layout)
        
        central_widget.setLayout(layout)
    
    def on_browse_clicked(self):
        """Handle Browse button click."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Image File",
            None,
            "Image Files (*.jpg *.jpeg *.png);;All Files (*)"
        )
        
        if file_path:
            self.image_path_field.setText(file_path)
    
    def on_scan_clicked(self):
        """Handle Scan button click."""
        
        image_path = self.image_path_field.text()
        
        if not image_path:
            self.show_error("Please select an image file first")
            return
        
        # Disable controls
        self.scan_btn.setEnabled(False)
        self.browse_btn.setEnabled(False)
        
        # Show progress
        self.status_label.setText("⏳ Scanning image...")
        self.status_label.setStyleSheet("QLabel { color: orange; font-weight: bold; }")
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(50)
        
        # Refresh UI
        QApplication.processEvents()
        
        try:
            # ✓ This is the ONLY call to the backend!
            result = self.scanner.start_scan(image_path)
            
            # Display results based on status
            if result.status == "success":
                self.display_results(result.data)
                self.status_label.setText("✓ Scan Successful")
                self.status_label.setStyleSheet("QLabel { color: green; font-weight: bold; }")
            else:
                # Display error
                error_msg = result.error or "Unknown error"
                self.display_error_results(error_msg)
                self.status_label.setText(f"✗ Scan Failed: {error_msg}")
                self.status_label.setStyleSheet("QLabel { color: red; font-weight: bold; }")
        
        except FileNotFoundError as e:
            self.show_error(f"Image not found: {str(e)}")
            self.status_label.setText("✗ File Not Found")
            self.status_label.setStyleSheet("QLabel { color: red; font-weight: bold; }")
        
        except Exception as e:
            self.show_error(f"Scan failed: {str(e)}")
            self.status_label.setText("✗ Scan Error")
            self.status_label.setStyleSheet("QLabel { color: red; font-weight: bold; }")
        
        finally:
            # Re-enable controls
            self.scan_btn.setEnabled(True)
            self.browse_btn.setEnabled(True)
            self.progress_bar.setVisible(False)
    
    def display_results(self, data):
        """Display extracted data in form fields."""
        
        self.patient_name_field.setText(data.get("patient_name", ""))
        self.date_field.setText(data.get("date", ""))
        self.patient_id_field.setText(data.get("patient_id", ""))
        self.insurance_id_field.setText(data.get("insurance_id", ""))
        self.provider_field.setText(data.get("provider", ""))
        self.medications_field.setText(data.get("medications", ""))
        self.stamp_field.setPlainText(data.get("stamps", ""))
    
    def display_error_results(self, error_msg):
        """Clear form and show error message."""
        
        self.clear_fields()
        self.stamp_field.setPlainText(f"ERROR: {error_msg}")
    
    def clear_fields(self):
        """Clear all form fields."""
        
        self.patient_name_field.clear()
        self.date_field.clear()
        self.patient_id_field.clear()
        self.insurance_id_field.clear()
        self.provider_field.clear()
        self.medications_field.clear()
        self.stamp_field.clear()
    
    def on_clear_clicked(self):
        """Handle Clear button click."""
        
        self.image_path_field.clear()
        self.clear_fields()
        self.status_label.setText("Ready")
        self.status_label.setStyleSheet("QLabel { color: blue; font-weight: bold; }")
        self.scanner.reset()
    
    def on_save_clicked(self):
        """Handle Save button click."""
        
        result = self.scanner.get_results()
        
        if not result:
            self.show_message("No results to save. Please scan an image first.")
            return
        
        # Suggest filename
        from datetime import datetime
        filename = f"scan_result_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Scan Result",
            filename,
            "JSON Files (*.json);;All Files (*)"
        )
        
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(result.to_json())
                
                self.show_message(f"Results saved successfully:\n{file_path}")
            
            except Exception as e:
                self.show_error(f"Failed to save: {str(e)}")
    
    def show_message(self, message):
        """Show information message."""
        QMessageBox.information(self, "Information", message)
    
    def show_error(self, message):
        """Show error message."""
        QMessageBox.critical(self, "Error", message)

def main():
    """Run the application."""
    
    app = QApplication(sys.argv)
    
    # Create and show window
    window = MedicalFormScannerGUI()
    window.show()
    
    # Run event loop
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
