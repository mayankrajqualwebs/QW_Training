
from pathlib import Path
from io import BytesIO

import fitz
import pytesseract
from PIL import Image

from app.services.documents.schemas import (
    DocumentExtraction,
    ExtractionBlock,
)

from app.services.documents.extraction import (
    generate_extraction_quality_report,
)


def run_ocr_on_pdf(
    file_path: str | Path,
    document: DocumentExtraction,
    dpi: int = 200,
) -> DocumentExtraction:
    """
    Run OCR only on PDF pages marked as needing OCR.

    Updates the existing DocumentExtraction object
    and returns it.
    """

    path = Path(file_path)

    if path.suffix.lower() != ".pdf":
        return document

    if dpi <= 0:
        raise ValueError("dpi must be positive")

    ocr_pages: list[int] = []
    ocr_errors: list[str] = []

    with fitz.open(path) as pdf:

        for page_result in document.pages:

            if not page_result.needs_ocr:
                continue

            page_number = page_result.page_number
            page_index = page_number - 1

            if page_index < 0 or page_index >= len(pdf):
                ocr_errors.append(
                    f"Invalid page number: {page_number}"
                )
                continue

            try:
                pdf_page = pdf[page_index]

                zoom = dpi / 72
                matrix = fitz.Matrix(zoom, zoom)

                pixmap = pdf_page.get_pixmap(
                    matrix=matrix,
                    alpha=False,
                )

                image_bytes = pixmap.tobytes("png")

                with Image.open(
                    BytesIO(image_bytes)
                ) as image:
                    # Ensure pytesseract receives a
                    # compatible image format.
                    image = image.convert("RGB")

                    ocr_text = pytesseract.image_to_string(
                        image,
                        config="--psm 3",
                    ).strip()

                if not ocr_text:
                    ocr_errors.append(
                        f"No text recognized on page "
                        f"{page_number}"
                    )
                    continue

                # Update page-level extraction data.
                page_result.text = ocr_text
                page_result.text_char_count = len(
                    ocr_text
                )
                page_result.extraction_type = "OCR"
                page_result.needs_ocr = False

                # Remove all previous extraction blocks
                # for this page. This prevents stale or
                # duplicate text from entering the pipeline.
                page_blocks = [
                    block
                    for block in document.blocks
                    if block.page_number == page_number
                ]

                if page_blocks:
                    first_page_block_index = min(
                        document.blocks.index(block)
                        for block in page_blocks
                    )

                    document.blocks = [
                        block
                        for block in document.blocks
                        if block.page_number != page_number
                    ]

                    ocr_block = ExtractionBlock(
                        block_type="paragraph",
                        text=ocr_text,
                        block_index=first_page_block_index,
                        page_number=page_number,
                    )

                    document.blocks.insert(
                        first_page_block_index,
                        ocr_block,
                    )

                else:
                    document.blocks.append(
                        ExtractionBlock(
                            block_type="paragraph",
                            text=ocr_text,
                            block_index=len(document.blocks),
                            page_number=page_number,
                        )
                    )

                # Keep block indices consistent after
                # replacing or inserting extraction blocks.
                for index, block in enumerate(
                    document.blocks
                ):
                    block.block_index = index

                ocr_pages.append(page_number)

            except Exception as exc:
                ocr_errors.append(
                    f"Page {page_number}: {str(exc)}"
                )

    # Store OCR execution details.
    document.metadata["ocr_report"] = {
        "ocr_pages": ocr_pages,
        "ocr_pages_count": len(ocr_pages),
        "ocr_errors": ocr_errors,
        "dpi": dpi,
    }

    # Refresh the extraction quality report.
    document.metadata["quality_report"] = (
        generate_extraction_quality_report(
            document.pages
        )
    )

    return document
