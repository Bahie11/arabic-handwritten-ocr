from paddleocr import PaddleOCR  # type: ignore

ocr = PaddleOCR(lang='arabic')
result = ocr.ocr("C:/Users/Beho/Pictures/Screenshots/Screenshot 2026-03-06 000434.png")
print(result)