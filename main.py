import base64
import hashlib
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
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
from sqlalchemy.orm import Session, defer

import quickbooks as qb
from approvals import Policy, Rules, current_rules, require_manager
from connection import Connection
from documents import Invoice, NonInvoice, render, sample
from gmail import CALLBACK
from inbox import Base, EmailSource, init_database
from notifications import Notification, Notifications
from providers import extract, provider
from receiving import Delivery, Order, Receipt, compare, record

engine = create_engine(
    os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://invoiceflow:localdemo@127.0.0.1:55432/invoiceflow",
    )
)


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


def sample_order(i, d):
    data = d.model_dump(include={"supplier", "currency", "total", "po", "items"})
    if i in (0, 7, 16):
        data["total"] = str(Decimal(d.total) - 100)
    order = Order(po=d.po, data=data)
    if i != 10:
        qty = d.items[0].quantity - int(i == 3)
        order.receipts.append(Receipt(reference="SAMPLE-" + d.po, quantities=[qty]))
    return order


def upgrade_samples(s):
    sample_pos = set(
        s.scalars(select(Bill.data["po"].as_string()).where(Bill.source == "Sample"))
    )
    if not sample_pos:
        return
    legacy = {
        o.po: o
        for o in s.scalars(select(Order))
        if "items" not in o.data and not o.receipts
    }
    for i in range(-1, 25):
        d = sample(i)
        if d.po not in sample_pos and i not in (-1, 4, 12):
            continue
        existing = legacy.get(d.po)
        if not existing:
            continue
        template = sample_order(i, d)
        if existing.data == {k: v for k, v in template.data.items() if k != "items"}:
            existing.data = template.data
            existing.receipts = list(template.receipts)


def seed(s):
    for i in range(24, -2, -1):
        d = sample(i)
        s.add(sample_order(i, d))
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
    init_database(engine)
    with Session(engine) as s, s.begin():
        if os.getenv("DEMO", "1") == "1" and not s.scalar(select(Bill.id)):
            seed(s)
        elif os.getenv("DEMO", "1") == "1":
            upgrade_samples(s)
        app.state.password = os.getenv("INVOICEFLOW_PASSWORD")
        app.state.manager_password = os.getenv("INVOICEFLOW_MANAGER_PASSWORD")
        if (
            app.state.manager_password
            and app.state.manager_password == app.state.password
        ):
            raise RuntimeError("Use a separate manager password.")
        if not s.get(Policy, 1):
            s.add(Policy(id=1, settings=Rules().model_dump()))
        if not app.state.password and (
            s.scalar(select(EmailSource.bill).limit(1))
            or s.scalar(
                select(Event.id)
                .where(Event.bill.is_(None), Event.action.like("Gmail%"))
                .limit(1)
            )
        ):
            raise RuntimeError(
                "Set INVOICEFLOW_PASSWORD for workspaces with Gmail imports."
            )
    app.state.sandbox = qb.Sandbox(engine, app.state.password)
    mail = Notifications(engine, lookup_invoice)
    app.state.mail = mail
    connection = Connection(engine, ingest, app.state.password)
    app.state.connection = connection
    if mail.mode == "smtp":
        mail.worker.start()
    try:
        yield
    finally:
        mail.stop.set()
        if connection.inbox:
            connection.inbox.close()
        if mail.worker.is_alive():
            mail.worker.join()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def authenticate(request, call_next):
    if request.url.path == "/healthz":
        return await call_next(request)
    if request.url.path in (CALLBACK, qb.CALLBACK):
        request.state.oauth = request.query_params
        request.scope["query_string"] = b""
    password = app.state.password
    if password:
        expected = b"Basic " + base64.b64encode(f"invoiceflow:{password}".encode())
        if not secrets.compare_digest(
            request.headers.get("authorization", "").encode(), expected
        ):
            return Response(
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="InvoiceFlow"'},
            )
        if (
            request.method not in ("GET", "HEAD")
            and request.headers.get("x-invoiceflow") != "1"
        ):
            return Response(status_code=403)
    response = await call_next(request)
    if password:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz", include_in_schema=False)
def health():
    with engine.connect() as conn:
        conn.execute(select(1))
    return {"status": "ok"}


@app.post("/api/quickbooks/connect")
def connect_quickbooks(response: Response):
    return app.state.sandbox.begin(response)


@app.get(qb.CALLBACK)
def quickbooks_callback(request: Request):
    return app.state.sandbox.finish(
        request.state.oauth, request.cookies.get("qbo_login", "")
    )


@app.post("/api/quickbooks/disconnect")
def disconnect_quickbooks():
    return app.state.sandbox.disconnect()


@app.post("/api/invoices/{id}/quickbooks")
def retry_quickbooks(id: int):
    with Session(engine) as s:
        bill = s.get(Bill, id, options=[defer(Bill.pdf)])
        if not bill or not bill.approved_po:
            raise HTTPException(409, "Approve the invoice first.")
        data = bill.data
    app.state.sandbox.post(id, data)
    return id


@app.post("/api/gmail/connect")
def connect_gmail(response: Response):
    return app.state.connection.begin(response)


@app.get(CALLBACK)
def gmail_callback(request: Request):
    params = request.state.oauth
    return app.state.connection.finish(
        params.get("state", ""),
        request.cookies.get("gmail_login", ""),
        params.get("code", ""),
    )


@app.post("/api/gmail/disconnect")
def disconnect_gmail():
    return app.state.connection.disconnect()


@app.post("/api/gmail/sync", status_code=202)
def sync():
    inbox = app.state.connection.inbox
    if not inbox:
        raise HTTPException(409, "Gmail is disabled.")
    if not inbox.status["running"]:
        inbox.wake.set()
    return {"queued": True}


@app.put("/api/approval-rules")
def change_rules(request: Request, rules: Rules):
    require_manager(request)
    with Session(engine) as s, s.begin():
        row = s.get(Policy, 1, with_for_update=True)
        if row.settings["version"] != rules.version:
            raise HTTPException(409, "Approval rules changed. Refresh before editing.")
        rules.version += 1
        row.settings = rules.model_dump()
        mail = app.state.mail
        if mail.mode != "off":
            for bill in s.scalars(
                select(Bill)
                .join(Notification, Notification.invoice_id == Bill.id)
                .options(defer(Bill.pdf))
                .where(Bill.approved_po.is_(None))
            ):
                mail.queue(s, review(s, bill, rules=rules))
        automatic = (
            f"Auto-approve below ${rules.auto_below}"
            if rules.automatic
            else "Auto-approval off"
        )
        s.add(
            Event(
                action=f"{automatic} · Manager above ${rules.manager_above}",
                at=datetime.now(UTC).isoformat(),
                snapshot={"number": "Approval rules", **row.settings},
            )
        )
    return rules


def money(v):
    if not re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", v):
        raise ValueError()
    return Decimal(v)


def review(s, b, used=None, rules=None):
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
        if not b.approved_po:
            differences = compare(order, d)
            if differences:
                errors.extend(differences)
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
        manager_required=bool(
            not b.approved_po and not errors and rules and rules.needs_manager(d)
        ),
        match=match,
        status="Approved" if b.approved_po else "Needs review" if errors else "Ready",
    )


def lookup_invoice(s, invoice_id):
    bill = s.get(Bill, invoice_id, options=[defer(Bill.pdf)])
    return review(s, bill, rules=current_rules(s)) if bill else None


@app.post("/api/invoices/{id}/retry-email")
def retry_email(id: int):
    if app.state.mail.mode != "smtp":
        raise HTTPException(409, "Email delivery is disabled.")
    with Session(engine) as s, s.begin():
        job = s.get(Notification, id, with_for_update=True)
        if not job or job.state != "failed":
            raise HTTPException(409, "No failed email to retry.")
        job.attempts = 0
        job.state = "pending"
        job.due = datetime.now(UTC)
    return id


@app.post("/api/orders/{po}/receipts", status_code=201)
def receive(po: str, delivery: Delivery):
    with Session(engine) as s, s.begin():
        rules = current_rules(s, lock=True)
        order = s.get(Order, po, with_for_update=True)
        if not order:
            raise HTTPException(404, "Purchase order not found.")
        if s.scalar(select(Bill.id).where(Bill.approved_po == po)):
            raise HTTPException(409, "This order is already approved.")
        try:
            record(order, delivery)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        s.flush()
        receipt = order.receipts[-1]
        s.add(
            Event(
                action=f"Receipt {receipt.reference} · {sum(receipt.quantities)} received",
                at=receipt.at,
                snapshot={"number": po, "quantities": receipt.quantities},
            )
        )
        if app.state.mail.mode != "off":
            for bill in s.scalars(
                select(Bill)
                .options(defer(Bill.pdf))
                .where(Bill.data["po"].as_string() == po, Bill.approved_po.is_(None))
            ):
                app.state.mail.queue(s, review(s, bill, rules=rules))
        return order.details()


@app.get("/api/dashboard")
def dashboard():
    with Session(engine) as s:
        rules = current_rules(s)
        orders = s.scalars(select(Order).order_by(Order.po.desc())).all()
        used = dict(
            s.execute(
                select(Bill.approved_po, Bill.id).where(Bill.approved_po.is_not(None))
            ).all()
        )
        connection = app.state.connection
        inbox = connection.inbox
        company = s.get(qb.Company, 1)
        sandbox = app.state.sandbox
        postings = {p.invoice_id: p.status() for p in s.scalars(select(qb.Posting))}
        emails = dict(s.execute(select(EmailSource.bill, EmailSource.details)).all())
        mail = app.state.mail
        alerts = (
            {n.invoice_id: n for n in s.scalars(select(Notification))}
            if mail.mode != "off"
            else {}
        )

        def invoice_row(b):
            invoice = review(s, b, used, rules)
            return dict(
                invoice,
                email=emails.get(b.id),
                posting=postings.get(b.id),
                notification=mail.status(alerts.get(b.id), invoice),
            )

        return {
            "rules": rules.model_dump(),
            "managerConfigured": bool(app.state.manager_password),
            "quickbooks": {
                "company": company.name if company else None,
                "realm": company.realm if company else None,
                "expense": sandbox.expense,
                "origin": sandbox.redirect.removesuffix(qb.CALLBACK),
            }
            if sandbox.enabled
            else None,
            "gmail": dict(inbox.status) if inbox else None,
            "gmailLabel": connection.label if connection.enabled else None,
            "invoices": [
                invoice_row(b)
                for b in s.scalars(
                    select(Bill).options(defer(Bill.pdf)).order_by(Bill.id.desc())
                )
            ],
            "orders": [o.details() for o in orders],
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
    return ingest(file.file.read(8000001))


def ingest(raw, email=None):
    if len(raw) > 8000000 or not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "Choose a PDF of up to 8 MB.")
    with Session(engine) as s:
        if s.scalar(
            select(Bill.id).where(Bill.digest == hashlib.sha256(raw).hexdigest())
        ):
            raise HTTPException(409, "This PDF is already in your inbox.")
    try:
        d, source = extract(raw)
    except NonInvoice as exc:
        kind = str(exc)
        if email is None:
            raise HTTPException(
                422, f"Document type: {kind}. Upload an invoice PDF."
            ) from exc
        with Session(engine) as s, s.begin():
            s.add(
                Event(
                    action=f"Gmail skipped · {kind}",
                    at=datetime.now(UTC).isoformat(),
                    snapshot={
                        "number": email.get("filename") or "PDF attachment",
                        "message_id": email["message_id"],
                    },
                )
            )
        return None
    except Exception as exc:
        raise HTTPException(
            422,
            "Extraction failed. Check the PDF or extraction settings and retry.",
        ) from exc
    with Session(engine) as s:
        b = make_bill(d, raw, source)
        s.add(b)
        try:
            audit(s, b, ("Gmail import · " if email else "Uploaded · ") + source)
            if email:
                s.add(EmailSource(bill=b.id, details=email))
            rules = current_rules(s, lock=True)
            queued = False
            if rules.automatic and app.state.manager_password and d.po:
                s.get(Order, d.po, with_for_update=True)
                if not review(s, b)["issues"] and rules.can_automate(d):
                    b.approved_po = d.po
                    audit(s, b, f"Auto-approved · below ${rules.auto_below}")
                    queued = app.state.sandbox.queue(s, b)
            if not b.approved_po and app.state.mail.mode != "off":
                app.state.mail.queue(s, review(s, b, rules=rules))
            invoice_id = b.id
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "Duplicate invoice for this supplier.")
    if queued:
        app.state.sandbox.post(invoice_id, d.model_dump())
    return invoice_id


@app.put("/api/invoices/{id}")
def save(request: Request, id: int, d: Invoice, version: int, approve: bool = False):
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
        action = "Details updated"
        rules = current_rules(s, lock=True)
        if approve:
            s.get(Order, d.po, with_for_update=True)
            errors = review(s, candidate)["issues"]
            if errors:
                raise HTTPException(422, " ".join(errors))
            action = "Approved"
            if rules.needs_manager(d):
                require_manager(request)
                action = "Manager approved"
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
            audit(s, b, action)
            if app.state.mail.mode != "off":
                app.state.mail.queue(s, review(s, b, rules=rules))
            queued = approve and app.state.sandbox.queue(s, b)
            s.commit()
        except IntegrityError:
            raise HTTPException(
                409, "Duplicate invoice or purchase order already used."
            )
    if queued:
        app.state.sandbox.post(id, candidate.data)
    return id


if Path("web/dist").exists():
    app.mount("/", StaticFiles(directory="web/dist", html=True))
