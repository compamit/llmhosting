import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, replace
from datetime import date, datetime
from math import ceil, fsum, isfinite
from posixpath import join, normpath
from statistics import median
from typing import Iterator
from xml.etree import ElementTree

import pdfplumber
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from PIL import Image, UnidentifiedImageError

from app.core.config import Settings
from app.evidence.vision import VisualAnalyzer


MAX_REFERENCES = 50_000
MAX_CONTENT_CHARS = 12_000
DEMAND_UNITS = {
    "ticket": "tickets", "claim": "claims", "call": "calls", "invoice": "invoices",
    "request": "requests", "transaction": "transactions", "document": "documents", "login": "logins",
    "interaction": "interactions", "message": "messages", "case": "cases",
}


@dataclass(frozen=True)
class Reference:
    locator: dict
    quote: str | None
    claim: dict
    preview: bytes | None = None


def excerpt(locator: dict, kind: str, value) -> Reference:
    full = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(full) > MAX_CONTENT_CHARS:
        raise ValueError("A source excerpt exceeded the configured extraction limit")
    return Reference(locator, full, {"kind": kind, "value": value, "status": "extracted"})


def visual(locator: dict, **metadata) -> Reference:
    return Reference(locator, None, {"kind": "image", "status": "pending_confirmation", **metadata})


def image_references(analyzer, image, locator, context, *, points=None, native_lines=()):
    result = analyzer.analyze(image, context)
    interpretation = result.metadata.get("interpretation")
    claim = {"kind": "image", "status": "pending_confirmation", "width": image.width, "height": image.height,
             "context": context, **result.metadata}
    if interpretation:
        claim["value"] = interpretation["summary"]
    yield Reference(locator, None, claim, result.preview)
    for index, line in enumerate(result.lines, 1):
        coordinates = {**locator, "ocr_line": index}
        if points:
            left, top, right, bottom = points
            x0, y0, x1, y1 = line.box
            coordinates["bbox"] = [round(value, 2) for value in [
                left + x0 * (right - left), top + y0 * (bottom - top),
                left + x1 * (right - left), top + y1 * (bottom - top),
            ]]
            if any(
                item["text"].strip().casefold() == line.text.casefold()
                and abs(item["top"] - coordinates["bbox"][1]) <= max(5, item["bottom"] - item["top"])
                and abs(item["x0"] - coordinates["bbox"][0]) <= 8
                for item in native_lines
            ):
                continue
        coordinates["image_box"] = [round(value, 4) for value in line.box]
        nearby = dict(context)
        if index > 1:
            nearby["previous_ocr_line"] = result.lines[index - 2].text[:600]
        if index < len(result.lines):
            nearby["next_ocr_line"] = result.lines[index].text[:600]
        yield Reference(coordinates, line.text, {"kind": "ocr_text", "value": line.text, "status": "extracted",
                                               "confidence": round(line.confidence, 4), "context": nearby})


def validate_archive(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 5_000 or sum(entry.file_size for entry in entries) > 80 * 1024**2:
            raise ValueError("Office archive exceeded extraction limits")


def pdf_references(data: bytes, analyzer: VisualAnalyzer) -> Iterator[Reference]:
    heading = None
    with pdfplumber.open(io.BytesIO(data)) as document:
        for page in document.pages:
            location = {"page": page.page_number}
            if not page.chars and (page.images or page.curves or page.rects or page.lines):
                bounds = page.bbox
                if analyzer.remaining <= 0:
                    yield visual({**location, "scan": True, "bbox": list(bounds)}, ocr_status="region_limit")
                    continue
                dpi = max(1, min(220, int(2400 * 72 / max(page.width, page.height))))
                image = page.to_image(resolution=dpi, antialias=True).original
                yield from image_references(analyzer, image, {**location, "scan": True, "bbox": list(bounds)},
                                            {"heading": heading} if heading else {}, points=bounds)
                continue
            tables = sorted(page.find_tables(), key=lambda table: (table.bbox[1], table.bbox[0]))
            positioned = []
            def outside_tables(obj):
                if obj["object_type"] != "char":
                    return True
                x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
                return not any(left <= x <= right and top <= y <= bottom for left, top, right, bottom in boxes)

            boxes = [table.bbox for table in tables]
            lines = page.filter(outside_tables).extract_text_lines(layout=False, return_chars=True)
            native_size = median(char["size"] for char in page.chars) if page.chars else 0
            headings = [(line["top"], line["text"]) for line in lines if line["chars"]
                        and median(char["size"] for char in line["chars"]) >= native_size * 1.25]
            for index, line in enumerate(lines, 1):
                bbox = [line["x0"], line["top"], line["x1"], line["bottom"]]
                item = excerpt(
                    {**location, "text_segment": index, "bbox": bbox}, "text", line["text"],
                )
                if name := next((value for top, value in reversed(headings) if top <= bbox[1]), heading):
                    item.claim["context"] = {"heading": name[:600]}
                positioned.append((bbox[1], bbox[0], item))
            for index, table in enumerate(tables, 1):
                for row, cells in enumerate(table.extract(), 1):
                    positioned.append((table.bbox[1], table.bbox[0], excerpt(
                        {**location, "table": index, "row": row, "bbox": table.bbox}, "table_row", cells,
                    )))
            for index, figure in enumerate(page.images, 1):
                page_left, page_top, page_right, page_bottom = page.bbox
                bounds = (max(page_left, figure["x0"]), max(page_top, figure["top"]),
                          min(page_right, figure["x1"]), min(page_bottom, figure["bottom"]))
                locator = {**location, "image": index, "bbox": list(bounds)}
                if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                    continue
                if min(bounds[2] - bounds[0], bounds[3] - bounds[1]) < 12 or analyzer.remaining <= 0:
                    positioned.append((bounds[1], bounds[0], visual(locator, ocr_status="small_region_or_limit")))
                    continue
                above = [line["text"] for line in lines if line["bottom"] <= bounds[1]]
                below = [line["text"] for line in lines if line["top"] >= bounds[3]]
                nearest_heading = next((value for top, value in reversed(headings) if top <= bounds[1]), heading)
                context = {key: text[:600] for key, text in {
                    "heading": nearest_heading, "before": " ".join(above[-2:]), "after": " ".join(below[:2]),
                }.items() if text}
                dpi = max(1, min(220, int(2400 * 72 / max(page.width, page.height))))
                crop = page.crop(bounds).to_image(resolution=dpi, antialias=True).original
                for ref in image_references(analyzer, crop, locator, context, points=bounds, native_lines=lines):
                    positioned.append((bounds[1], bounds[0], ref))
            if headings:
                heading = headings[-1][1]
            for _, _, reference in sorted(positioned, key=lambda entry: entry[:2]):
                yield reference


def word_references(data: bytes, analyzer: VisualAnalyzer) -> Iterator[Reference]:
    validate_archive(data)
    document = Document(io.BytesIO(data))
    section = None
    heading = ""
    preceding = ""
    blocks = list(document.iter_inner_content())
    for number, block in enumerate(blocks, 1):
        locator = {"block": number}
        if isinstance(block, Paragraph):
            if block.text.strip():
                style = block.style.name if block.style else ""
                if style.startswith("Heading ") or style == "Title":
                    section = number
                    heading = block.text.strip()
                    yield excerpt(locator, "heading", block.text)
                else:
                    item = excerpt({**locator, **({"section_block": section} if section else {})}, "text", block.text)
                    if heading:
                        item.claim["context"] = {"heading": heading[:600]}
                    yield item
        elif isinstance(block, Table):
            if section is not None:
                locator["section_block"] = section
            for row, cells in enumerate(block.rows, 1):
                item = excerpt({**locator, "row": row}, "table_row", [cell.text for cell in cells.cells])
                if heading:
                    item.claim["context"] = {"heading": heading[:600]}
                yield item
        blips = block._element.xpath(".//a:blip")
        for image_index, blip in enumerate(blips, 1):
            image_locator = {**locator, "image": image_index}
            if section is not None:
                image_locator["section_block"] = section
            drawing = next((item for item in blip.iterancestors() if item.tag == qn("w:drawing")), None)
            properties = drawing.xpath(".//wp:docPr") if drawing is not None else []
            alt = (properties[0].get("descr") or properties[0].get("title")) if properties else None
            following = blocks[number] if number < len(blocks) else None
            cell = next((item for item in blip.iterancestors() if item.tag == qn("w:tc")), None)
            if cell is not None:
                row = cell.getparent()
                image_locator["row"] = len(row.xpath("preceding-sibling::w:tr")) + 1
                image_locator["cell"] = len(cell.xpath("preceding-sibling::w:tc")) + 1
            context = {key: text.strip()[:600] for key, text in {
                "heading": heading, "before": preceding, "after": following.text if isinstance(following, Paragraph) else "",
                "paragraph": block.text if isinstance(block, Paragraph) else "",
                "table_cell": " ".join(cell.xpath(".//w:t/text()")) if cell is not None else "", "alt_text": alt,
            }.items() if text and text.strip()}
            image_part = document.part.related_parts.get(blip.get(qn("r:embed")))
            if image_part is None or analyzer.remaining <= 0:
                yield visual(image_locator, context=context, ocr_status="unavailable_or_limit")
                continue
            try:
                with Image.open(io.BytesIO(image_part.blob)) as image:
                    yield from image_references(analyzer, image, image_locator, context)
            except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
                yield visual(image_locator, context=context, ocr_status="unsupported_image")
        if isinstance(block, Paragraph) and block.text.strip():
            preceding = block.text.strip()


def profile_tables(references: list[Reference]) -> list[dict]:
    """Profile independent table blocks while retaining physical row numbers."""
    groups = {}
    for reference in references:
        if reference.claim["kind"] != "table_row":
            continue
        scope = {key: value for key, value in reference.locator.items() if key in {"sheet", "page", "block", "table", "slide"}}
        groups.setdefault(tuple(scope.items()), []).append(reference)
    profiles = []
    for scope, entries in groups.items():
        profiles.extend(table_profile(dict(scope), header, rows) for header, rows in table_blocks(entries))
    return profiles


def table_blocks(entries):
    header, rows = None, []
    previous = 0
    for entry in entries:
        row = entry.claim["value"]
        values = [value for value in row if value is not None and str(value).strip()]
        named_columns = len(values) >= 2 and all(
            isinstance(value, str) and re.search(r"[A-Za-z\u0080-\uffff]", value)
            and not MONTH_LABEL.fullmatch(value.strip()) for value in values
        )
        if entry.claim.get("table_header") or (named_columns and (header is None or entry.locator["row"] > previous + 1)):
            if header is not None and rows:
                yield header, rows
            header, rows = entry, []
        elif header is not None and values:
            rows.append(entry)
        previous = entry.locator["row"]
    if header is not None and rows:
        yield header, rows


def table_profile(scope, header, records):
        headers = header.claim["value"]
        rows = [(entry.locator["row"], entry.claim["value"]) for entry in records]
        samples = [{"row": index, "values": row} for index, row in rows[:5]]
        columns: dict[int, list[float]] = {}
        for _, row in rows:
            for index, cell in enumerate(row):
                if isinstance(cell, bool) or not isinstance(cell, (int, float, str)):
                    continue
                try:
                    value = float(str(cell).replace(",", "") if isinstance(cell, str)
                                  and re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", cell.strip()) else cell)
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
                "p95": values[ceil(len(values) * 0.95) - 1], "min": values[0], "max": values[-1],
            })
        return {"sheet": None, **scope, "header_row": header.locator["row"], "last_row": rows[-1][0],
                "headers": headers, "row_count": len(rows), "sample_rows": samples, "numeric_columns": stats}


def spreadsheet_references(data: bytes) -> Iterator[Reference]:
    validate_archive(data)
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in sorted(book.worksheets, key=lambda item: bool(COVER_SHEET.search(item.title))):
            cover = bool(COVER_SHEET.search(sheet.title))
            rows = sheet.iter_rows(values_only=True)
            if cover:
                retained = list(row_references(rows, {"sheet": sheet.title}))
                meaningful = any(item.claim.get("table_header") or item.claim.get("tabular_metrics") for item in retained)
                if not meaningful:
                    yield Reference({"sheet": sheet.title}, None, {"kind": "cover_metadata", "status": "extracted"})
                    continue
                yield from retained
            else:
                yield from row_references(rows, {"sheet": sheet.title})
    finally:
        book.close()


COVER_SHEET = re.compile(r"\b(cover(?: page)?|revision(?: history)?|version (?:history|control|tracking)|table of contents|toc)\b", re.I)
MONTH_LABEL = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:[ .\-/]+\d{2,4})?)$", re.I,
)

PRESENTATION_NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}


def slide_references(data: bytes, analyzer: VisualAnalyzer):
    validate_archive(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())

        def relationships(part):
            directory, filename = part.rsplit("/", 1)
            target_file = f"{directory}/_rels/{filename}.rels"
            if target_file not in names:
                return {}
            root = ElementTree.fromstring(archive.read(target_file))
            return {item.attrib["Id"]: normpath(join(directory, item.attrib["Target"])).lstrip("/")
                    for item in root if item.get("TargetMode") != "External"}

        presentation = "ppt/presentation.xml"
        root = ElementTree.fromstring(archive.read(presentation))
        parts = relationships(presentation)
        rel = f"{{{PRESENTATION_NS['r']}}}"
        for number, slide in enumerate(root.findall("p:sldIdLst/p:sldId", PRESENTATION_NS), 1):
            part = parts[slide.attrib[f"{rel}id"]]
            if not part.startswith("ppt/slides/"):
                raise ValueError("Invalid slide relationship")
            surface = ElementTree.fromstring(archive.read(part))
            paragraphs = []
            for shape in surface.findall(".//p:sp/p:txBody", PRESENTATION_NS):
                paragraphs.extend("".join(p.itertext()) for p in shape.findall("a:p", PRESENTATION_NS))
            paragraphs = [" ".join(value.split()) for value in paragraphs if value.strip()]
            for index, value in enumerate(paragraphs, 1):
                yield excerpt({"slide": number, "text_segment": index}, "text", value)
            for index, table in enumerate(surface.findall(".//a:tbl", PRESENTATION_NS), 1):
                rows = [[ " ".join(cell.itertext()).strip() for cell in row.findall("a:tc", PRESENTATION_NS)]
                        for row in table.findall("a:tr", PRESENTATION_NS)]
                yield from row_references(rows, {"slide": number, "table": index})
            assets = relationships(part)
            for index, image in enumerate(surface.findall(".//p:pic//a:blip", PRESENTATION_NS), 1):
                locator = {"slide": number, "image": index}
                context = {"heading": paragraphs[0][:600], "nearby_text": " ".join(paragraphs[1:])[:600]} if paragraphs else {}
                asset = assets.get(image.get(f"{rel}embed"))
                if not asset or not asset.startswith("ppt/media/") or asset not in names:
                    yield visual(locator, context=context, ocr_status="unavailable")
                    continue
                try:
                    with Image.open(io.BytesIO(archive.read(asset))) as bitmap:
                        yield from image_references(analyzer, bitmap, locator, context)
                except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
                    yield visual(locator, context=context, ocr_status="unsupported_image")


def structural_scope(locator):
    for key in ("sheet", "page", "slide", "section_block", "block"):
        if key in locator:
            return ("block" if key == "section_block" else key, locator[key])
    return ("document", 1)


def classify_references(references):
    groups = {}
    for reference in references:
        groups.setdefault(structural_scope(reference.locator), []).append(reference)
    classes = {}
    for scope, items in groups.items():
        prose = " ".join(item.quote or "" for item in items if item.claim["kind"] in {"text", "heading"})
        if any(item.claim["kind"] == "table_row" for item in items):
            classes[scope] = "QUANTITATIVE_TABLE"
        elif any(item.claim["kind"] in {"image", "ocr_text"} for item in items):
            classes[scope] = "VISUAL_DIAGRAM"
        elif all(item.claim["kind"] == "cover_metadata" for item in items) or re.fullmatch(
            r"(?:table of contents|contents|cover page)\s*", prose, re.I
        ):
            classes[scope] = "COVER_OR_TOC"
        elif re.search(r"\b(?:terms and conditions|legal notice|privacy policy|data protection)\b", prose[:300], re.I):
            classes[scope] = "LEGAL_BOILERPLATE"
        else:
            classes[scope] = "NARRATIVE_SCOPE"
    return [replace(ref, claim={**ref.claim, "triage": classes[structural_scope(ref.locator)]}) for ref in references]


def row_references(rows, scope):
    layout = None
    for index, row in enumerate(rows, 1):
        if not any(value is not None and str(value).strip() for value in row):
            layout = None
            continue
        ref = excerpt({**scope, "row": index}, "table_row", list(row))
        if header := workbook_layout(index, row):
            layout = header
            ref.claim["table_header"] = True
        elif layout and (metrics := workbook_metrics(layout, row)):
            ref.claim["tabular_metrics"] = metrics
        yield ref


def workbook_layout(number, row):
    columns = {re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip(): index
               for index, value in enumerate(row) if isinstance(value, str)}

    def locate(*labels):
        return next((columns[label] for label in labels if label in columns), None)

    period = locate("month", "reporting month", "calendar month", "period")
    tickets = locate("total tickets", "monthly ticket volume", "ticket volume", "ticket count", "tickets", "incident volume month")
    incidents = locate("incidents", "incident count", "incident volume")
    requests = locate("service requests", "service request count", "request volume")
    agents = locate("active support agents", "support agents", "support headcount", "support staff")
    named_units = {}
    for label, index in columns.items():
        match = re.fullmatch(r"(?:total )?(?:api )?(" + "|".join(DEMAND_UNITS) + r")s?(?: (?:volume|count))?", label)
        if match:
            named_units[index] = DEMAND_UNITS[match[1]]
    if period is not None and (tickets is not None or (incidents is not None and requests is not None)
                               or agents is not None or named_units):
        return {"row": number, "period": period, "tickets": tickets, "incidents": incidents, "requests": requests,
                "agents": agents, "named_units": named_units}
    return None


def workbook_metrics(layout, row):
    def value(index):
        return row[index] if index is not None and index < len(row) else None

    def count(index):
        raw = value(index)
        if isinstance(raw, bool) or raw is None:
            return None
        try:
            number = float(str(raw).replace(",", ""))
        except ValueError:
            return None
        return int(number) if isfinite(number) and 0 <= number <= 10**10 and number.is_integer() else None

    period = value(layout["period"])
    if isinstance(period, (date, datetime)):
        period = period.strftime("%Y-%m")
    if not isinstance(period, str) or not MONTH_LABEL.fullmatch(period.strip()):
        return []
    period = period.strip().casefold()
    total = count(layout["tickets"])
    volume_columns = [layout["tickets"]]
    if total is None and layout["tickets"] is None:
        incidents, requests = count(layout["incidents"]), count(layout["requests"])
        if incidents is not None and requests is not None:
            total = incidents + requests
            volume_columns = [layout["incidents"], layout["requests"]]
    metrics = []
    if total is not None:
        metrics.append({"metric": "monthly_intake_volume", "value": total, "unit": "items/month",
                        "period": period, "columns": [column + 1 for column in volume_columns]})
    agents = count(layout["agents"])
    if agents:
        metrics.append({"metric": "support_active_users", "value": agents, "unit": "users", "period": period,
                        "columns": [layout["agents"] + 1]})
    for column, unit in layout["named_units"].items():
        if unit != "tickets" and (observed := count(column)) is not None:
            metrics.append({"metric": f"{unit}_per_month", "value": observed, "unit": f"{unit}/month",
                            "period": period, "columns": [column + 1], "business_volume": True})
    return metrics


def extract(suffix: str, data: bytes, settings: Settings | None = None) -> list[Reference]:
    analyzer = VisualAnalyzer(settings)
    if suffix == ".pdf":
        references = pdf_references(data, analyzer)
    elif suffix == ".docx":
        references = word_references(data, analyzer)
    elif suffix == ".xlsx":
        references = spreadsheet_references(data)
    elif suffix == ".pptx":
        references = slide_references(data, analyzer)
    elif suffix in {".png", ".jpg", ".jpeg"}:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != ("PNG" if suffix == ".png" else "JPEG"):
                raise ValueError("Image signature does not match the extension")
            return classify_references(list(image_references(analyzer, image, {"image": 1}, {})))
    else:
        text = data.decode("utf-8-sig")
        if suffix == ".csv":
            references = row_references(csv.reader(io.StringIO(text, newline=""), strict=True), {})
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
    return classify_references(results)
