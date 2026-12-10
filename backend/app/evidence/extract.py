import csv
import io
import json
import zipfile
from dataclasses import dataclass
from typing import Iterator

import pdfplumber
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from PIL import Image


MAX_REFERENCES = 50_000
MAX_CONTENT_CHARS = 12_000


@dataclass(frozen=True)
class Reference:
    locator: dict
    quote: str | None
    claim: dict


def excerpt(locator: dict, kind: str, value) -> Reference:
    full = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(full) > MAX_CONTENT_CHARS:
        raise ValueError("A source excerpt exceeded the configured extraction limit")
    return Reference(locator, full, {"kind": kind, "value": value, "status": "extracted"})


def visual(locator: dict, **metadata) -> Reference:
    return Reference(locator, None, {"kind": "image", "status": "pending_confirmation", **metadata})


def validate_archive(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 5_000 or sum(entry.file_size for entry in entries) > 80 * 1024**2:
            raise ValueError("Office archive exceeded extraction limits")


def pdf_references(data: bytes) -> Iterator[Reference]:
    with pdfplumber.open(io.BytesIO(data)) as document:
        for page in document.pages:
            location = {"page": page.page_number}
            content = page.extract_text(layout=True).strip()
            if content:
                for index, start in enumerate(range(0, len(content), 8_000), 1):
                    yield excerpt({**location, "text_segment": index}, "text", content[start:start + 8_000])
            for index, table in enumerate(page.find_tables(), 1):
                for row, cells in enumerate(table.extract(), 1):
                    yield excerpt({**location, "table": index, "row": row, "bbox": table.bbox}, "table_row", cells)
            for index, figure in enumerate(page.images, 1):
                yield visual({**location, "image": index}, bbox=[
                    figure["x0"], figure["top"], figure["x1"], figure["bottom"],
                ])


def word_references(data: bytes) -> Iterator[Reference]:
    validate_archive(data)
    document = Document(io.BytesIO(data))
    for number, block in enumerate(document.iter_inner_content(), 1):
        if isinstance(block, Paragraph):
            if block.text.strip():
                yield excerpt({"block": number}, "text", block.text)
        elif isinstance(block, Table):
            for row, cells in enumerate(block.rows, 1):
                yield excerpt({"block": number, "row": row}, "table_row", [cell.text for cell in cells.cells])
        for image_index, _ in enumerate(block._element.xpath(".//a:blip"), 1):
            yield visual({"block": number, "image": image_index})


def spreadsheet_references(data: bytes) -> Iterator[Reference]:
    validate_archive(data)
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book.worksheets:
            for index, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if any(cell is not None for cell in row):
                    yield excerpt({"sheet": sheet.title, "row": index}, "table_row", list(row))
    finally:
        book.close()


def extract(suffix: str, data: bytes) -> list[Reference]:
    if suffix == ".pdf":
        references = pdf_references(data)
    elif suffix == ".docx":
        references = word_references(data)
    elif suffix == ".xlsx":
        references = spreadsheet_references(data)
    elif suffix in {".png", ".jpg", ".jpeg"}:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != ("PNG" if suffix == ".png" else "JPEG"):
                raise ValueError("Image signature does not match the extension")
            image.verify()
            return [visual({"image": 1}, width=image.width, height=image.height)]
    else:
        text = data.decode("utf-8-sig")
        if suffix == ".csv":
            references = (
                excerpt({"row": index}, "table_row", row)
                for index, row in enumerate(csv.reader(io.StringIO(text, newline=""), strict=True), 1)
            )
        elif suffix in {".md", ".txt"}:
            references = (
                excerpt({"line": index}, "text", line)
                for index, line in enumerate(text.splitlines(), 1) if line.strip()
            )
        else:
            raise ValueError("Unsupported evidence format")
    results = []
    for reference in references:
        if len(results) == MAX_REFERENCES:
            raise ValueError("Too many source references in one artifact")
        results.append(reference)
    return results
