import io
import sys
from pathlib import Path

from docx import Document
from docx.shared import Inches
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas


def raster(*lines: str) -> bytes:
    image = Image.new("RGB", (1100, 390), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=52)
    for i, line in enumerate(lines):
        draw.text((55, 65 + i * 82), line, font=font, fill="black")
    result = io.BytesIO()
    image.save(result, format="PNG")
    return result.getvalue()


def fixtures() -> dict[str, bytes]:
    scan = io.BytesIO()
    page = Canvas(scan, pagesize=(612, 792))
    page.drawImage(ImageReader(io.BytesIO(raster("Service desk volume", "Expected active users: 80"))),
                   24, 520, width=564, height=200)
    page.save()

    mixed = io.BytesIO()
    page = Canvas(mixed, pagesize=(612, 792))
    page.setFont("Helvetica-Bold", 19)
    page.drawString(30, 735, "Infrastructure operations")
    page.setFont("Helvetica", 12)
    page.drawString(30, 705, "Regional crew staffing")
    page.drawImage(ImageReader(io.BytesIO(raster("Expected active users: 90"))),
                   30, 490, width=552, height=196)
    page.drawString(30, 465, "Figure A. Weekend shift")
    page.save()

    report = Document()
    report.add_heading("Support desk operations", 1)
    report.add_paragraph("Weekday support roster")
    cell = report.add_table(rows=1, cols=1).cell(0, 0)
    cell.paragraphs[0].add_run().add_picture(io.BytesIO(raster("Expected active users: 70")), width=Inches(4))
    report.add_paragraph("Figure B. Staffing excerpt", style="Caption")
    word = io.BytesIO()
    report.save(word)
    return {"scanned.pdf": scan.getvalue(), "embedded.pdf": mixed.getvalue(), "embedded.docx": word.getvalue(),
            "standalone.png": raster("Expected active users: 60")}


if __name__ == "__main__":
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    for name, data in fixtures().items():
        (output / name).write_bytes(data)
