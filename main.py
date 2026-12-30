import hashlib
import os
import re
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from sqlalchemy import (
    JSON,
    Column,
    Integer,
    LargeBinary,
    String,
    create_engine,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, defer

from documents import Invoice, render, sample
from providers import extract, provider

engine = create_engine(
    os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://invoiceflow:localdemo@127.0.0.1:55432/invoiceflow",
    )
)


class Base(DeclarativeBase):
    pass


class Bill(Base):
    __tablename__ = "invoices"
    id = Column(Integer, primary_key=True)
    data = Column(JSON, nullable=False)
    pdf = Column(LargeBinary, nullable=False)
    digest = Column(String, unique=True)
    identity = Column(String, unique=True)
    approved_po = Column(String, unique=True)
    source = Column(String)
    version = Column(Integer, default=1)


class Order(Base):
    __tablename__ = "orders"
    po = Column(String, primary_key=True)
    data = Column(JSON)


class Event(Base):
    __tablename__ = "activity"
    id = Column(Integer, primary_key=True)
    bill = Column(Integer)
    action = Column(String)
    at = Column(String)
    snapshot = Column(JSON)


def audit(s, b, action):
    s.flush()
    s.add(
        Event(
            bill=b.id,
            action=action,
            at=datetime.now(UTC).isoformat(),
            snapshot=b.data,
        )
    )


def identity(d):
    if d.supplier.strip() and d.number.strip():
        return repr((d.supplier.strip().casefold(), d.number.strip().casefold()))


def make_bill(d, raw, source):
    return Bill(
        data=d.model_dump(),
        pdf=raw,
        digest=hashlib.sha256(raw).hexdigest(),
        identity=identity(d),
        source=source,
    )


def seed(s):
    for i in range(24, -2, -1):
        d = sample(i)
        order = d.model_dump(include={"supplier", "currency", "total", "po"})
        if i in (0, 7, 16):
            order["total"] = str(Decimal(d.total) - 100)
        s.add(Order(po=d.po, data=order))
        if i < 0:
            continue
        if i in (4, 12):
            d.po = ""
        b = make_bill(d, render(d), "Sample")
        s.add(b)
        audit(s, b, "Sample imported")
        if i not in (0, 1, 3, 4, 6, 7, 10, 12, 13, 16, 20):
            b.approved_po = d.po
            audit(s, b, "Approved")


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    with Session(engine) as s, s.begin():
        if os.getenv("DEMO", "1") == "1" and not s.scalar(select(Bill.id)):
            seed(s)
    yield


app = FastAPI(lifespan=lifespan)


def money(v):
    if not re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", v):
        raise ValueError()
    return Decimal(v)


def review(s, b, used=None):
    d = Invoice(**b.data)
    errors = []
    if not identity(d):
        errors.append("Supplier and invoice number are required.")
    try:
        if date.fromisoformat(d.due) < date.fromisoformat(d.issued):
            errors.append("Due date precedes issue date.")
    except ValueError:
        errors.append("Check the issue and due dates.")
    try:
        if not d.items or any(not x.description.strip() for x in d.items):
            errors.append("Complete the line items.")
        if money(d.total) <= 0 or sum(
            x.quantity * money(x.unit_price) for x in d.items
        ) + money(d.tax) != money(d.total):
            errors.append("Line items plus tax must equal the total.")
    except ValueError:
        errors.append("Check all amounts. Use up to two decimal places.")
    order = s.get(Order, d.po) if d.po else None
    match = "Missing"
    if not order:
        errors.append("Enter a valid purchase order number.")
    else:
        match = "Matched"
        for key in ["supplier", "currency", "total"]:
            val = getattr(d, key)
            expected = order.data[key]
            if (
                Decimal(val) != Decimal(expected)
                if key == "total" and re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", val)
                else val.strip().casefold() != expected.casefold()
            ):
                errors.append(f"PO {key} is {expected}.")
                match = "Mismatch"
        if used is None:
            used = dict(
                s.execute(
                    select(Bill.approved_po, Bill.id).where(Bill.approved_po == d.po)
                ).all()
            )
        if used.get(d.po) not in (None, b.id):
            errors.append("Purchase order already used.")
            match = "In use"
    return dict(
        **b.data,
        id=b.id,
        source=b.source,
        version=b.version,
        issues=errors,
        match=match,
        status="Approved" if b.approved_po else "Needs review" if errors else "Ready",
    )


@app.get("/api/dashboard")
def dashboard():
    with Session(engine) as s:
        orders = s.scalars(select(Order).order_by(Order.po.desc())).all()
        used = dict(
            s.execute(
                select(Bill.approved_po, Bill.id).where(Bill.approved_po.is_not(None))
            ).all()
        )
        return {
            "invoices": [
                review(s, b, used)
                for b in s.scalars(
                    select(Bill).options(defer(Bill.pdf)).order_by(Bill.id.desc())
                )
            ],
            "orders": [o.data for o in orders],
            "events": [
                {
                    "id": e.id,
                    "bill": e.bill,
                    "action": e.action,
                    "number": e.snapshot["number"],
                    "at": e.at,
                }
                for e in s.scalars(select(Event).order_by(Event.id.desc()))
            ],
            "provider": provider(),
            "demo": os.getenv("DEMO", "1") == "1",
        }


@app.get("/api/sample")
def example():
    return Response(
        render(sample(-1)),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="INV-4087.pdf"'},
    )


@app.get("/api/invoices/{id}/pdf")
def pdf(id: int):
    with Session(engine) as s:
        b = s.get(Bill, id)
        if not b:
            raise HTTPException(404)
        return Response(b.pdf, media_type="application/pdf")


@app.post("/api/invoices", status_code=201)
def upload(file: UploadFile):
    raw = file.file.read(8000001)
    if len(raw) > 8000000 or not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "Choose a PDF of up to 8 MB.")
    with Session(engine) as s:
        if s.scalar(
            select(Bill.id).where(Bill.digest == hashlib.sha256(raw).hexdigest())
        ):
            raise HTTPException(409, "This PDF is already in your inbox.")
    try:
        d, source = extract(raw)
    except Exception as exc:
        raise HTTPException(
            422,
            "Extraction failed. Check the PDF or extraction settings and retry.",
        ) from exc
    with Session(engine) as s:
        b = make_bill(d, raw, source)
        s.add(b)
        try:
            audit(s, b, "Uploaded · " + source)
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "Duplicate invoice for this supplier.")
        return b.id


@app.put("/api/invoices/{id}")
def save(id: int, d: Invoice, version: int, approve: bool = False):
    with Session(engine) as s:
        b = s.get(Bill, id)
        if not b:
            raise HTTPException(404)
        if b.approved_po or b.version != version:
            raise HTTPException(
                409, "Invoice changed or already approved. Refresh the page."
            )
        d.po = d.po.strip().upper()
        d.currency = d.currency.strip().upper()
        candidate = make_bill(d, b.pdf, b.source)
        candidate.id = id
        errors = review(s, candidate)["issues"]
        if approve and errors:
            raise HTTPException(422, " ".join(errors))
        try:
            result = s.execute(
                update(Bill)
                .where(Bill.id == id, Bill.version == version)
                .values(
                    data=candidate.data,
                    identity=identity(d),
                    approved_po=d.po if approve else None,
                    version=version + 1,
                )
            )
            if not result.rowcount:
                raise HTTPException(409, "Refresh to get the latest invoice.")
            s.refresh(b)
            audit(s, b, "Approved" if approve else "Details updated")
            s.commit()
        except IntegrityError:
            raise HTTPException(
                409, "Duplicate invoice or purchase order already used."
            )
        return id


if Path("web/dist").exists():
    app.mount("/", StaticFiles(directory="web/dist", html=True))
