from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from zipfile import BadZipFile

import pymupdf as fitz
from openpyxl.utils.exceptions import InvalidFileException
from pdfminer.pdfparser import PDFSyntaxError
from pdfminer.psparser import PSEOF


@dataclass
class ExtractedPage:
    page_number: int
    text: str
    method: str


def extract_document(filename: str, content: bytes) -> list[ExtractedPage]:
    extension = filename.rsplit(".", 1)[-1].lower()
    try:
        if extension == "pdf":
            return _extract_pdf(content)
        if extension in {"jpg", "jpeg", "png"}:
            return [_extract_image(content, 1)]
        if extension == "csv":
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = content.decode("latin-1")
            return [ExtractedPage(1, text, "CSV")]
        if extension == "xlsx":
            from openpyxl import load_workbook

            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
            pages = [
                ExtractedPage(index, "\n".join("\t\t".join(str(cell or "") for cell in row) for row in sheet.iter_rows(values_only=True)), "XLSX")
                for index, sheet in enumerate(workbook.worksheets, start=1)
            ]
            workbook.close()
            return pages
    except (fitz.FileDataError, PDFSyntaxError, PSEOF, BadZipFile, InvalidFileException, OSError) as exc:
        raise ValueError("The uploaded statement is unreadable or damaged") from exc
    raise ValueError("Unsupported statement file type")


def _extract_pdf(content: bytes) -> list[ExtractedPage]:
    import pdfplumber

    with pdfplumber.open(BytesIO(content)) as table_document:
        pdf_tables = [page.extract_tables() for page in table_document.pages]
    pages = []
    with fitz.open(stream=content, filetype="pdf") as document:
        if document.page_count == 0:
            raise ValueError("The PDF contains no pages")
        for index, page in enumerate(document, start=1):
            text = page.get_text("text").strip()
            table_text = []
            if index <= len(pdf_tables):
                for table in pdf_tables[index - 1] or []:
                    table_text.extend("\t\t".join(str(cell or "") for cell in row) for row in table)
            if table_text:
                text = "\n".join(part for part in (text, "\n".join(table_text)) if part)
            if text:
                pages.append(ExtractedPage(index, text, "PDF_TEXT"))
                continue
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            pages.append(_extract_image(pixmap.tobytes("png"), index))
    return pages


def _extract_image(content: bytes, page_number: int) -> ExtractedPage:
    from PIL import Image
    import numpy as np

    image = np.array(Image.open(BytesIO(content)).convert("RGB"))
    results = _ocr().ocr(image, cls=True)
    lines = []
    for block in results or []:
        for item in block or []:
            if len(item) > 1 and item[1]:
                lines.append(str(item[1][0]))
    if not lines:
        raise ValueError("No readable text was found in the scanned document")
    return ExtractedPage(page_number, "\n".join(lines), "PADDLE_OCR")


@lru_cache(maxsize=1)
def _ocr():
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise RuntimeError("Scanned documents require the optional PaddleOCR and PaddlePaddle packages") from exc
    return PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
