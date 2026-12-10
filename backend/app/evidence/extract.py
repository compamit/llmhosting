import csv
import io
import json
import zipfile
from dataclasses import dataclass
from math import ceil, fsum, isfinite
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
            tables = sorted(page.find_tables(), key=lambda table: (table.bbox[1], table.bbox[0]))
            positioned = []
            def outside_tables(obj):
                if obj["object_type"] != "char":
                    return True
                x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                return not any(left <= x <= right and top <= y <= bottom for left, top, right, bottom in boxes)

            boxes = [table.bbox for table in tables]
            lines = page.filter(outside_tables).extract_text_lines(layout=False, return_chars=False)
            for index, line in enumerate(lines, 1):
                bbox = [line["x0"], line["top"], line["x1"], line["bottom"]]
                positioned.append((bbox[1], bbox[0], excerpt(
                    {**location, "text_segment": index, "bbox": bbox}, "text", line["text"],
                )))
            for index, table in enumerate(tables, 1):
                for row, cells in enumerate(table.extract(), 1):
                    positioned.append((table.bbox[1], table.bbox[0], excerpt(
                        {**location, "table": index, "row": row, "bbox": table.bbox}, "table_row", cells,
                    )))
            for index, figure in enumerate(page.images, 1):
                positioned.append((figure["top"], figure["x0"], visual({**location, "image": index}, bbox=[
                    figure["x0"], figure["top"], figure["x1"], figure["bottom"],
                ])))
            for _, _, reference in sorted(positioned, key=lambda entry: entry[:2]):
                yield reference


def word_references(data: bytes) -> Iterator[Reference]:
    validate_archive(data)
    document = Document(io.BytesIO(data))
    section = None
    for number, block in enumerate(document.iter_inner_content(), 1):
        locator = {"block": number}
        if isinstance(block, Paragraph):
            if block.text.strip():
                style = block.style.name if block.style else ""
                if style.startswith("Heading ") or style == "Title":
                    section = number
                    yield excerpt(locator, "heading", block.text)
                else:
                    yield excerpt({**locator, **({"section_block": section} if section else {})}, "text", block.text)
        elif isinstance(block, Table):
            if section is not None:
                locator["section_block"] = section
            for row, cells in enumerate(block.rows, 1):
                yield excerpt({**locator, "row": row}, "table_row", [cell.text for cell in cells.cells])
        for image_index, _ in enumerate(block._element.xpath(".//a:blip"), 1):
            yield visual({**locator, "image": image_index})


def profile_tables(references: list[Reference]) -> list[dict]:
    """Profile XLSX sheets or a CSV file over the same rows cited by extraction."""
    groups: dict[str | None, list[Reference]] = {}
    for reference in references:
        if reference.claim["kind"] != "table_row" or set(reference.locator) - {"sheet", "row"}:
            continue
        if any(cell is not None and cell != "" for cell in reference.claim["value"]):
            groups.setdefault(reference.locator.get("sheet"), []).append(reference)
    profiles = []
    for sheet, entries in groups.items():
        header, *records = entries
        headers = header.claim["value"]
        rows = [(entry.locator["row"], entry.claim["value"]) for entry in records]
        samples = [{"row": index, "values": row} for index, row in rows[:5]]
        columns: dict[int, list[float]] = {}
        for _, row in rows:
            for index, cell in enumerate(row):
                if isinstance(cell, bool) or not isinstance(cell, (int, float, str)):
                    continue
                try:
                    value = float(cell)
                except (ValueError, OverflowError):
                    continue
                if isfinite(value):
                    columns.setdefault(index, []).append(value)
        stats = []
        for index, values in sorted(columns.items()):
            values.sort()
            try:
                total = fsum(values)
            except OverflowError:
                total = None
            stats.append({
                "column": index + 1, "numeric_count": len(values), "sum": total,
                "average": total / len(values) if total is not None else None,
                "p95": values[ceil(len(values) * 0.95) - 1], "max": values[-1],
            })
        profiles.append({"sheet": sheet, "header_row": header.locator["row"], "headers": headers,
                         "row_count": len(rows), "sample_rows": samples, "numeric_columns": stats})
    return profiles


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
