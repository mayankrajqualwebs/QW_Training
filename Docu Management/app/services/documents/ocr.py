from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
import os
from pathlib import Path

import fitz
import pytesseract
from PIL import Image, ImageOps

from app.services.documents.extraction import (
    generate_extraction_quality_report,
)
from app.services.documents.schemas import (
    DocumentExtraction,
    ExtractionBlock,
)


def _preprocess_image_for_ocr(image: Image.Image) -> Image.Image:
    """
    Preprocess rendered page image for higher Tesseract OCR accuracy:
    convert to grayscale and apply automatic contrast stretching.
    """
    gray = image.convert("L")
    return ImageOps.autocontrast(gray)


def _ocr_single_page_bytes(page_number: int, image_bytes: bytes) -> tuple[int, str]:
    """
    Run preprocessed Tesseract OCR on a single rendered page's PNG bytes.
    """
    with Image.open(BytesIO(image_bytes)) as image:
        processed = _preprocess_image_for_ocr(image)
        ocr_text = pytesseract.image_to_string(
            processed,
            config="--psm 3",
        ).strip()
    return page_number, ocr_text


def run_ocr_on_pdf(
    file_path: str | Path,
    document: DocumentExtraction,
    dpi: int = 200,
    max_workers: int | None = None,
) -> DocumentExtraction:
    """
    Run parallel, preprocessed OCR on PDF pages marked as needing OCR.

    Updates the existing DocumentExtraction object and returns it.
    """
    path = Path(file_path)

    if path.suffix.lower() != ".pdf":
        return document

    if dpi <= 0:
        raise ValueError("dpi must be positive")

    ocr_pages: list[int] = []
    ocr_errors: list[str] = []

    pages_needing_ocr = [p for p in document.pages if p.needs_ocr]
    if not pages_needing_ocr:
        document.metadata["ocr_report"] = {
            "ocr_pages": [],
            "ocr_pages_count": 0,
            "ocr_errors": [],
            "dpi": dpi,
        }
        return document

    # 1. Render pages sequentially (PyMuPDF document handles are not thread-safe)
    rendered_tasks: list[tuple[int, bytes]] = []
    page_lookup = {p.page_number: p for p in pages_needing_ocr}

    with fitz.open(path) as pdf:
        zoom = dpi / 72
        matrix = fitz.Matrix(zoom, zoom)

        for page_result in pages_needing_ocr:
            page_number = page_result.page_number
            page_index = page_number - 1

            if page_index < 0 or page_index >= len(pdf):
                ocr_errors.append(f"Invalid page number: {page_number}")
                continue

            try:
                pixmap = pdf[page_index].get_pixmap(matrix=matrix, alpha=False)
                rendered_tasks.append((page_number, pixmap.tobytes("png")))
            except Exception as exc:
                ocr_errors.append(f"Page {page_number} render error: {str(exc)}")

    # 2. Execute Tesseract OCR in parallel across threads
    worker_count = max_workers or min(4, max(1, os.cpu_count() or 2), len(rendered_tasks) or 1)
    ocr_results: dict[int, str] = {}

    if rendered_tasks:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_to_page = {
                executor.submit(_ocr_single_page_bytes, page_num, img_bytes): page_num
                for page_num, img_bytes in rendered_tasks
            }
            for future in as_completed(future_to_page):
                page_num = future_to_page[future]
                try:
                    p_num, text = future.result()
                    if not text:
                        ocr_errors.append(f"No text recognized on page {p_num}")
                    else:
                        ocr_results[p_num] = text
                except Exception as exc:
                    ocr_errors.append(f"Page {page_num}: {str(exc)}")

    # 3. Merge OCR text back into document pages and blocks in page order
    for page_number in sorted(ocr_results.keys()):
        ocr_text = ocr_results[page_number]
        page_result = page_lookup[page_number]

        page_result.text = ocr_text
        page_result.text_char_count = len(ocr_text)
        page_result.extraction_type = "OCR"
        page_result.needs_ocr = False

        page_blocks = [
            block for block in document.blocks if block.page_number == page_number
        ]

        if page_blocks:
            first_page_block_index = min(
                document.blocks.index(block) for block in page_blocks
            )
            document.blocks = [
                block for block in document.blocks if block.page_number != page_number
            ]
            ocr_block = ExtractionBlock(
                block_type="paragraph",
                text=ocr_text,
                block_index=first_page_block_index,
                page_number=page_number,
            )
            document.blocks.insert(first_page_block_index, ocr_block)
        else:
            document.blocks.append(
                ExtractionBlock(
                    block_type="paragraph",
                    text=ocr_text,
                    block_index=len(document.blocks),
                    page_number=page_number,
                )
            )

        ocr_pages.append(page_number)

    # Keep block indices consistent
    for index, block in enumerate(document.blocks):
        block.block_index = index

    document.metadata["ocr_report"] = {
        "ocr_pages": ocr_pages,
        "ocr_pages_count": len(ocr_pages),
        "ocr_errors": ocr_errors,
        "dpi": dpi,
        "parallel_workers": worker_count,
    }

    document.metadata["quality_report"] = generate_extraction_quality_report(
        document.pages
    )

    return document
