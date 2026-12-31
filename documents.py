import io
import re
from datetime import date, timedelta
from decimal import Decimal

from pydantic import BaseModel, Field
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas


class Item(BaseModel):
    description: str
    quantity: int = Field(ge=1, le=1000000)
    unit_price: str


class Invoice(BaseModel):
    supplier: str
    number: str
    issued: str
    due: str
    po: str
    currency: str
    total: str
    tax: str
    items: list[Item]


class NonInvoice(Exception):
    pass


def parse_labels(raw):
    pdf = PdfReader(io.BytesIO(raw))
    if len(pdf.pages) > 10:
        raise ValueError()
    content = "\n".join(p.extract_text() for p in pdf.pages)

    heading = content.strip().split("\n", 1)[0].strip()
    for pattern, kind in [
        (r"(?:sales |payment )?receipt", "receipt"),
        (r"quote|quotation|estimate", "quote"),
        (r"credit (?:note|memo)", "credit note"),
        (r"pro[ -]?forma invoice", "other"),
    ]:
        if re.fullmatch(pattern, heading, re.IGNORECASE):
            raise NonInvoice(kind)

    def get(label):
        match = re.search(
            rf"^(?:{label})[ \t]*[:#][ \t]*(.*)$", content, re.IGNORECASE | re.MULTILINE
        )
        return match[1].strip() if match else ""

    if not re.fullmatch(
        r"(?:tax |commercial )?invoice", heading, re.IGNORECASE
    ) and not (
        get("Invoice|Invoice number")
        and get("Supplier|Vendor")
        and get("Total|Amount due")
    ):
        raise ValueError("Unrecognized document")

    def amount(value):
        return value.replace(",", "").strip("$ ")

    items = [
        Item(description=a.strip(), quantity=int(b), unit_price=amount(c))
        for a, b, c in re.findall(
            r"^Item: (.*?) \| (\d+) \| (.+)$", content, re.MULTILINE
        )
    ]
    return Invoice(
        supplier=get("Supplier|Vendor"),
        number=get("Invoice|Invoice number"),
        issued=get("Issued|Invoice date"),
        due=get("Due|Due date"),
        po=get("PO|Purchase order"),
        currency=get("Currency"),
        total=amount(get("Total|Amount due")),
        tax=amount(get("Tax|VAT")),
        items=items,
    ), "Local parser"


def sample(i):
    names = [
        "Northstar Studio",
        "Vertex Labs",
        "Orbit Logistics",
        "Forma Design",
        "Summit Supply",
        "Layers Cloud",
        "Aperture Works",
        "Bolt Systems",
        "Pine & Co",
        "Arcwell Media",
        "Nova Print",
        "Helix Digital",
        "Meridian Office",
    ]
    prices = [2400, 865, 425, 1800, 320, 149, 2100, 680, 160, 840, 340, 1420, 250]
    j = i % len(names)
    issued = date.today() - timedelta(days=i * 2 // 3)
    price = Decimal(prices[j])
    qty = 1 + i % 4
    tax = price * qty * Decimal("0.05")
    return Invoice(
        supplier=names[j],
        number=f"INV-{4086 - i}",
        issued=str(issued),
        due=str(issued + timedelta(days=30)),
        po=f"PO-{2384 - i}",
        currency="USD",
        total=f"{price * qty + tax:.2f}",
        tax=f"{tax:.2f}",
        items=[
            Item(
                description=[
                    "Design services",
                    "Consulting",
                    "Freight",
                    "Brand design",
                    "Equipment",
                    "Cloud subscription",
                    "Photography",
                    "Maintenance",
                    "Materials",
                    "Campaign services",
                    "Printing",
                    "Development",
                    "Office supplies",
                ][j],
                quantity=qty,
                unit_price=f"{price:.2f}",
            )
        ],
    )


def render(inv):
    buf = io.BytesIO()
    c = Canvas(buf, pagesize=(595, 842))
    c.setTitle(inv.number)
    c.setFillColorRGB(0.3, 0.24, 0.85)
    c.rect(0, 825, 595, 17, fill=1, stroke=0)
    c.setFont("Helvetica-Bold", 30)
    c.drawString(50, 740, "INVOICE")
    c.setFillColorRGB(0.1, 0.12, 0.2)
    c.setFont("Helvetica", 15)
    for n, (k, v) in enumerate(
        [
            ("Supplier", inv.supplier),
            ("Invoice", inv.number),
            ("Issued", inv.issued),
            ("Due", inv.due),
            ("PO", inv.po),
            ("Currency", inv.currency),
        ]
    ):
        c.drawString(50, 680 - n * 30, f"{k}: {v}")
    c.line(50, 490, 545, 490)
    c.drawString(50, 455, "Description   |   Quantity   |   Unit price")
    for n, it in enumerate(inv.items):
        c.drawString(
            50,
            415 - 25 * n,
            f"Item: {it.description} | {it.quantity} | {it.unit_price}",
        )
    c.line(50, 360, 545, 360)
    c.drawString(50, 320, "Tax: " + inv.tax)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(50, 275, "Total: " + inv.total)
    c.save()
    return buf.getvalue()
