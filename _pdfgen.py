"""Clean marksheet PDF generation (reportlab) from parsed portal data."""
from __future__ import annotations

import io
from datetime import datetime
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from _portal import ResultData

NAVY = colors.HexColor("#1d3a6e")
LIGHT = colors.HexColor("#eaf0fa")
GREY = colors.HexColor("#555555")


def build_marksheet_pdf(result: ResultData, session_label: str, semester_label: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, topMargin=14 * mm, bottomMargin=14 * mm,
        leftMargin=14 * mm, rightMargin=14 * mm,
        title=f"Magadh University Marksheet {session_label} {semester_label}",
    )
    title = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=17, leading=21,
                           textColor=colors.white, alignment=1)
    sub = ParagraphStyle("s", fontName="Helvetica", fontSize=10, leading=13,
                         textColor=colors.white, alignment=1)
    cell = ParagraphStyle("c", fontName="Helvetica", fontSize=9.5, leading=12.5)
    cellb = ParagraphStyle("cb", parent=cell, fontName="Helvetica-Bold")
    foot = ParagraphStyle("f", fontName="Helvetica-Oblique", fontSize=8, leading=10.5,
                          textColor=GREY)

    story = []
    header = Table(
        [[Paragraph("MAGADH UNIVERSITY, BODH GAYA", title)],
         [Paragraph(f"UG Marksheet &nbsp;|&nbsp; Session {session_label} &nbsp;|&nbsp; {semester_label}", sub)]],
        colWidths=[doc.width],
    )
    header.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("TOPPADDING", (0, 0), (-1, 0), 10),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(header)
    story.append(Spacer(1, 6 * mm))

    if result.details:
        rows = []
        items = list(result.details.items())
        for i in range(0, len(items), 2):
            chunk = items[i:i + 2]
            row = []
            for k, v in chunk:
                row += [Paragraph(k, cellb), Paragraph(str(v), cell)]
            while len(row) < 4:
                row += [Paragraph("", cell), Paragraph("", cell)]
            rows.append(row)
        t = Table(rows, colWidths=[doc.width * 0.22, doc.width * 0.28,
                                   doc.width * 0.22, doc.width * 0.28])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), LIGHT),
            ("BACKGROUND", (2, 0), (2, -1), LIGHT),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d4ea")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(t)
        story.append(Spacer(1, 5 * mm))

    subject_tables = [t for t in result.tables if len(t) >= 2 and max(len(r) for r in t) >= 3]
    for table in subject_tables[:3]:
        ncol = max(len(r) for r in table)
        data = []
        for r_i, row in enumerate(table):
            cells = [Paragraph(str(c), cellb if r_i == 0 else cell) for c in row]
            while len(cells) < ncol:
                cells.append(Paragraph("", cell))
            data.append(cells)
        t = Table(data, colWidths=[doc.width / ncol] * ncol, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d4ea")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(t)
        story.append(Spacer(1, 4 * mm))

    if not subject_tables and result.text_lines:
        story.append(Paragraph("Result Details", cellb))
        story.append(Spacer(1, 2 * mm))
        for line in result.text_lines[:60]:
            story.append(Paragraph(line.replace("&", "&amp;"), cell))
        story.append(Spacer(1, 4 * mm))

    now = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d %b %Y, %I:%M %p IST")
    story.append(Spacer(1, 3 * mm))
    story.append(Paragraph(
        f"Generated on {now} by MuGayaBot from the official Magadh University portal "
        "(magadhonline). This is a student copy for convenience; the official "
        "marksheet is issued by the university/college.", foot))
    doc.build(story)
    return buf.getvalue()
