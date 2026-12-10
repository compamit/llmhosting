from io import BytesIO
from xml.sax.saxutils import escape


FORMATS = {
    "md": "text/markdown",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def blocks(lines):
    """Yield the shared proposal headings, paragraphs and table rows."""
    pending = []
    for line in [*lines, ""]:
        line = "".join(character for character in line if ord(character) >= 32 or character == "\t")
        if line.startswith("|---"):
            continue
        if line.startswith("| "):
            pending.append([cell.strip().replace("\\|", "|") for cell in line[1:-1].split(" | ")])
            continue
        if pending:
            yield "table", pending
            pending = []
        if line.startswith("# "):
            yield "title", line[2:]
        elif line.startswith("## "):
            yield "heading", line[3:]
        elif line.startswith("### "):
            yield "subheading", line[4:]
        elif line:
            yield "paragraph", line.replace("**", "").replace("&lt;", "<").replace("&gt;", ">")


def render(lines: list[str], format: str) -> bytes:
    if format == "md":
        return ("\n".join(lines) + "\n").encode("utf-8")
    output = BytesIO()
    if format == "docx":
        from docx import Document

        document = Document()
        for kind, content in blocks(lines):
            if kind == "table":
                table = document.add_table(rows=0, cols=len(content[0]))
                table.style = "Light Shading Accent 1"
                for row in content:
                    cells = table.add_row().cells
                    for i, value in enumerate(row):
                        cells[i].text = value
            elif kind in ("title", "heading", "subheading"):
                document.add_heading(content, ("title", "heading", "subheading").index(kind))
            else:
                document.add_paragraph(content)
        document.save(output)
    else:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        styles = getSampleStyleSheet()
        elements = []
        for kind, content in blocks(lines):
            if kind == "table":
                rows = [[Paragraph(escape(value), styles["BodyText"]) for value in row] for row in content]
                table = Table(rows, colWidths=[468 / len(rows[0])] * len(rows[0]), repeatRows=1)
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e4eff7")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f8fa")]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]))
                elements.extend((table, Spacer(1, 7)))
            else:
                style = {"title": "Title", "heading": "Heading1", "subheading": "Heading2",
                         "paragraph": "BodyText"}[kind]
                elements.append(Paragraph(escape(content), styles[style]))
        SimpleDocTemplate(output, pagesize=letter, title="Enterprise LLM assessment").build(elements)
    return output.getvalue()
