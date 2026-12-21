"""Pure-Python digital and degraded scanned PDF invoice generator."""

from __future__ import annotations

import hashlib
import io
import random
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PdfStyle = Literal["digital", "scanned"]


@dataclass(frozen=True)
class PdfInvoiceLine:
    """Line item rendered on a generated vendor invoice PDF."""

    line_number: int
    sku: str
    description: str
    qty: Decimal
    unit_price: Decimal
    line_total: Decimal


def _ascii_safe(value: str) -> str:
    return value.encode("latin-1", errors="replace").decode("latin-1")


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _render_digital_invoice_pdf(
    *,
    invoice_number: str,
    entity_code: str,
    vendor_name: str,
    po_number: str | None,
    invoice_date: date,
    due_date: date,
    currency_code: str,
    subtotal: Decimal,
    tax: Decimal,
    freight: Decimal,
    total_amount: Decimal,
    lines: list[PdfInvoiceLine],
    note: str | None = None,
) -> bytes:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, _ascii_safe(vendor_name), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        6,
        _ascii_safe(
            f"INVOICE: {invoice_number}    ENTITY: {entity_code}    "
            f"PO: {po_number or 'NONE (NON-PO)'}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.cell(
        0,
        6,
        _ascii_safe(
            f"Invoice Date: {invoice_date.isoformat()}    "
            f"Due Date: {due_date.isoformat()}    Currency: {currency_code}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(12, 7, "#", border=1)
    pdf.cell(32, 7, "SKU", border=1)
    pdf.cell(78, 7, "Description", border=1)
    pdf.cell(18, 7, "Qty", border=1, align="R")
    pdf.cell(24, 7, "Unit Price", border=1, align="R")
    pdf.cell(26, 7, "Line Total", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    for line in lines:
        pdf.cell(12, 7, str(line.line_number), border=1)
        pdf.cell(32, 7, _ascii_safe(line.sku[:16]), border=1)
        pdf.cell(78, 7, _ascii_safe(line.description[:44]), border=1)
        pdf.cell(18, 7, f"{line.qty:.2f}", border=1, align="R")
        pdf.cell(24, 7, f"{line.unit_price:.2f}", border=1, align="R")
        pdf.cell(
            26,
            7,
            f"{line.line_total:.2f}",
            border=1,
            align="R",
            new_x="LMARGIN",
            new_y="NEXT",
        )

    pdf.ln(4)
    pdf.set_font("Helvetica", "", 10)
    for label, amount in (
        ("Subtotal", subtotal),
        ("Tax", tax),
        ("Freight", freight),
        ("TOTAL DUE", total_amount),
    ):
        if label == "TOTAL DUE":
            pdf.set_font("Helvetica", "B", 11)
        pdf.cell(140, 7, label, align="R")
        pdf.cell(
            50,
            7,
            f"{amount:.2f} {currency_code}",
            align="R",
            new_x="LMARGIN",
            new_y="NEXT",
        )

    if note:
        pdf.ln(5)
        pdf.set_font("Helvetica", "I", 9)
        pdf.multi_cell(0, 6, _ascii_safe(f"Vendor Note: {note}"))

    return bytes(pdf.output())


def _render_scanned_invoice_pdf(
    *,
    invoice_number: str,
    entity_code: str,
    vendor_name: str,
    po_number: str | None,
    invoice_date: date,
    due_date: date,
    currency_code: str,
    subtotal: Decimal,
    tax: Decimal,
    freight: Decimal,
    total_amount: Decimal,
    lines: list[PdfInvoiceLine],
    note: str | None = None,
) -> bytes:
    """Render a skewed, cloudy, grainy image-only PDF with zero embedded text layer."""
    seed_int = int.from_bytes(hashlib.sha256(invoice_number.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed_int)

    width, height = 1240, 1754
    bg_color = (234, 231, 224)
    ink_color = (48, 48, 52)
    faint_line = (165, 162, 155)

    img = Image.new("RGB", (width, height), color=bg_color)
    draw = ImageDraw.Draw(img)

    # Cloudy uneven scanner lighting bands
    for band_y in range(0, height, 42):
        shade_delta = rng.randint(-9, 7)
        band_color = (
            max(0, min(255, bg_color[0] + shade_delta)),
            max(0, min(255, bg_color[1] + shade_delta)),
            max(0, min(255, bg_color[2] + shade_delta)),
        )
        draw.rectangle([(0, band_y), (width, band_y + 42)], fill=band_color)

    # Faint cloudy smudges
    for _ in range(6):
        cx = rng.randint(120, width - 120)
        cy = rng.randint(120, height - 120)
        rx = rng.randint(90, 220)
        ry = rng.randint(60, 160)
        draw.ellipse([(cx - rx, cy - ry), (cx + rx, cy + ry)], fill=(224, 221, 214))

    font_title = ImageFont.load_default(size=34)
    font_head = ImageFont.load_default(size=22)
    font_body = ImageFont.load_default(size=20)
    font_small = ImageFont.load_default(size=18)

    y = 95
    draw.text((85, y), _ascii_safe(vendor_name), fill=ink_color, font=font_title)
    y += 56
    draw.text(
        (85, y),
        _ascii_safe(
            f"INVOICE: {invoice_number}   |   ENTITY: {entity_code}   |   "
            f"PO: {po_number or 'NONE (NON-PO)'}"
        ),
        fill=ink_color,
        font=font_head,
    )
    y += 38
    draw.text(
        (85, y),
        _ascii_safe(
            f"Invoice Date: {invoice_date.isoformat()}   |   "
            f"Due Date: {due_date.isoformat()}   |   Currency: {currency_code}"
        ),
        fill=ink_color,
        font=font_body,
    )
    y += 46
    draw.line([(85, y), (width - 85, y)], fill=faint_line, width=2)
    y += 22

    # Line-item table header
    draw.text((85, y), "#", fill=ink_color, font=font_head)
    draw.text((135, y), "SKU", fill=ink_color, font=font_head)
    draw.text((335, y), "Description", fill=ink_color, font=font_head)
    draw.text((795, y), "Qty", fill=ink_color, font=font_head)
    draw.text((905, y), "Unit Price", fill=ink_color, font=font_head)
    draw.text((1045, y), "Total", fill=ink_color, font=font_head)
    y += 34
    draw.line([(85, y), (width - 85, y)], fill=faint_line, width=2)
    y += 18

    for line in lines:
        draw.text((85, y), str(line.line_number), fill=ink_color, font=font_body)
        draw.text((135, y), _ascii_safe(line.sku[:15]), fill=ink_color, font=font_body)
        draw.text((335, y), _ascii_safe(line.description[:38]), fill=ink_color, font=font_body)
        draw.text((795, y), f"{line.qty:.2f}", fill=ink_color, font=font_body)
        draw.text((905, y), f"{line.unit_price:.2f}", fill=ink_color, font=font_body)
        draw.text((1045, y), f"{line.line_total:.2f}", fill=ink_color, font=font_body)
        y += 36

    y += 24
    draw.line([(680, y), (width - 85, y)], fill=faint_line, width=2)
    y += 20

    for label, amount in (
        ("Subtotal", subtotal),
        ("Tax", tax),
        ("Freight", freight),
        ("TOTAL DUE", total_amount),
    ):
        font_use = font_head if label == "TOTAL DUE" else font_body
        draw.text((760, y), f"{label}:", fill=ink_color, font=font_use)
        draw.text((955, y), f"{amount:.2f} {currency_code}", fill=ink_color, font=font_use)
        y += 36

    if note:
        y += 32
        draw.rectangle([(85, y - 10), (width - 85, y + 110)], outline=faint_line, width=2)
        for wrapped in _wrap_text(f"Vendor Note: {note}", 82):
            draw.text((102, y), _ascii_safe(wrapped), fill=ink_color, font=font_small)
            y += 28

    # Grainy scanner speckle noise & dust
    for _ in range(9500):
        px = rng.randint(0, width - 1)
        py = rng.randint(0, height - 1)
        grain = rng.randint(110, 210) if rng.random() < 0.7 else rng.randint(40, 105)
        img.putpixel((px, py), (grain, grain, grain))

    # Slight fax/scanner skew and cloudy blur
    angle = rng.choice([-1.0, 1.0]) * rng.uniform(1.1, 2.2)
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=(220, 217, 210))
    img = img.filter(ImageFilter.GaussianBlur(radius=0.9))

    jpeg_buf = io.BytesIO()
    img.save(jpeg_buf, format="JPEG", quality=38, subsampling=2)
    jpeg_buf.seek(0)

    pdf = FPDF(unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    pdf.image(jpeg_buf, x=0, y=0, w=210, h=297)
    return bytes(pdf.output())


def render_invoice_pdf(
    *,
    invoice_number: str,
    entity_code: str,
    vendor_name: str,
    po_number: str | None,
    invoice_date: date,
    due_date: date,
    currency_code: str,
    subtotal: Decimal,
    tax: Decimal,
    freight: Decimal,
    total_amount: Decimal,
    lines: list[PdfInvoiceLine],
    note: str | None = None,
    pdf_style: PdfStyle = "digital",
) -> bytes:
    """Render a deterministic vendor invoice PDF ('digital' or cloudy/grainy 'scanned')."""
    if pdf_style == "scanned":
        return _render_scanned_invoice_pdf(
            invoice_number=invoice_number,
            entity_code=entity_code,
            vendor_name=vendor_name,
            po_number=po_number,
            invoice_date=invoice_date,
            due_date=due_date,
            currency_code=currency_code,
            subtotal=subtotal,
            tax=tax,
            freight=freight,
            total_amount=total_amount,
            lines=lines,
            note=note,
        )
    return _render_digital_invoice_pdf(
        invoice_number=invoice_number,
        entity_code=entity_code,
        vendor_name=vendor_name,
        po_number=po_number,
        invoice_date=invoice_date,
        due_date=due_date,
        currency_code=currency_code,
        subtotal=subtotal,
        tax=tax,
        freight=freight,
        total_amount=total_amount,
        lines=lines,
        note=note,
    )
