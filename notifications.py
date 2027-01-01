import logging
import os
import smtplib
import ssl
from datetime import UTC, datetime, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid
from threading import Event, Thread
from urllib.parse import urlsplit

from sqlalchemy import Column, DateTime, Integer, String, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from inbox import Base


class Notification(Base):
    __tablename__ = "invoice_notifications"
    invoice_id = Column(Integer, primary_key=True)
    route = Column(String, nullable=False)
    message_id = Column(String, nullable=False, unique=True)
    attempts = Column(Integer, nullable=False)
    state = Column(String, nullable=False)
    due = Column(DateTime(timezone=True), index=True)


def route(invoice):
    if invoice["status"] == "Approved":
        return None
    if invoice["issues"]:
        return "Review required"
    if invoice["manager_required"]:
        return "Manager approval required"
    return "Approval required"


def clean(value):
    return " ".join(value.split())[:160] or "Missing"


class Notifications:
    def __init__(self, engine, lookup):
        self.engine = engine
        self.lookup = lookup
        self.mode = os.getenv("NOTIFICATION_MODE", "off")
        if self.mode not in ("off", "preview", "smtp"):
            raise ValueError("Use off, preview or smtp for NOTIFICATION_MODE.")
        self.stop = Event()
        self.worker = Thread(target=self.run, daemon=True)
        if self.mode == "off":
            return
        self.url = os.getenv("INVOICEFLOW_URL", "http://127.0.0.1:8040").rstrip("/")
        parsed = urlsplit(self.url)
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.hostname
            or parsed.username
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Invalid INVOICEFLOW_URL")
        self.sender = os.getenv("SMTP_FROM", "invoiceflow@example.test")
        self.accounting = os.getenv("ACCOUNTING_EMAIL", "accounting@example.test")
        self.manager = os.getenv("MANAGER_EMAIL", "manager@example.test")
        for address in (self.sender, self.accounting, self.manager):
            if not Address(addr_spec=address).domain:
                raise ValueError("Set a valid email address.")
        if self.mode == "smtp":
            for name in ("SMTP_FROM", "SMTP_HOST", "ACCOUNTING_EMAIL", "MANAGER_EMAIL"):
                if not os.getenv(name):
                    raise ValueError(f"Set {name} for SMTP notifications.")
            self.host = os.environ["SMTP_HOST"]
            self.port = int(os.getenv("SMTP_PORT", "587"))
            self.user = os.getenv("SMTP_USER")
            self.password = os.getenv("SMTP_PASSWORD")
            if bool(self.user) != bool(self.password):
                raise ValueError("Set both SMTP_USER and SMTP_PASSWORD.")

    def queue(self, s, invoice):
        if self.mode == "off":
            return
        target = route(invoice)
        job = s.get(Notification, invoice["id"], with_for_update=True)
        if not target:
            if job:
                s.delete(job)
            return
        if (
            job
            and job.route == target
            and (self.mode == "preview" or job.state != "preview")
        ):
            return
        if not job:
            job = Notification(invoice_id=invoice["id"])
            s.add(job)
        job.route = target
        job.message_id = make_msgid(domain=self.sender.rsplit("@", 1)[1])
        job.attempts = 0
        job.state = "preview" if self.mode == "preview" else "pending"
        job.due = None if self.mode == "preview" else datetime.now(UTC)

    def compose(self, job, invoice):
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = self.manager if invoice["manager_required"] else self.accounting
        msg["Message-ID"] = job.message_id
        number = clean(invoice["number"])
        msg["Subject"] = f"InvoiceFlow · {job.route} · {number}"
        lines = [
            f"Invoice {number} from {clean(invoice['supplier'])}",
            f"Total: {clean(invoice['currency'])} {clean(invoice['total'])}",
            f"Due: {clean(invoice['due'])}",
            f"Purchase order: {clean(invoice['po'])}",
            "",
        ]
        if invoice["issues"]:
            lines.extend(
                [
                    "Resolve these issues before approval:",
                    *[f"- {clean(issue)}" for issue in invoice["issues"]],
                ]
            )
        else:
            lines.append(
                "The purchase order and recorded deliveries match. Review the original PDF and approve the invoice in InvoiceFlow."
            )
        lines.extend(["", f"Open invoice: {self.url}/?invoice={job.invoice_id}"])
        msg.set_content("\n".join(lines))
        return msg

    def status(self, job, invoice):
        if not job or self.mode == "off" or not route(invoice):
            return None
        preview = job.state == "preview" or (
            self.mode == "preview" and job.state != "sent"
        )
        result = {"state": "preview" if preview else job.state, "route": job.route}
        if preview:
            msg = self.compose(job, invoice)
            result.update(
                to=str(msg["To"]), subject=str(msg["Subject"]), body=msg.get_content()
            )
        return result

    def send(self, message):
        with smtplib.SMTP(self.host, self.port, timeout=12) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(message)

    def deliver_one(self):
        if self.mode != "smtp":
            return False
        now = datetime.now(UTC)
        with Session(self.engine) as s, s.begin():
            job = s.scalar(
                select(Notification)
                .where(Notification.due <= now)
                .order_by(Notification.due)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if not job:
                return False
            invoice = self.lookup(s, job.invoice_id)
            if not invoice or not route(invoice):
                s.delete(job)
                return True
            if route(invoice) != job.route:
                self.queue(s, invoice)
                return True
            if job.attempts >= 3:
                job.state = "failed"
                job.due = None
                return True
            message = self.compose(job, invoice)
            job.attempts += 1
            attempt = job.attempts
            job.due = now + timedelta(minutes=5)
            key = job.message_id
        try:
            self.send(message)
            state, due = "sent", None
        except (OSError, ValueError):
            state, due = (
                ("failed", None)
                if attempt >= 3
                else ("retrying", datetime.now(UTC) + timedelta(minutes=attempt))
            )
        with self.engine.begin() as conn:
            conn.execute(
                update(Notification)
                .where(Notification.message_id == key, Notification.attempts == attempt)
                .values(state=state, due=due)
            )
        return True

    def run(self):
        while not self.stop.is_set():
            try:
                if self.deliver_one():
                    continue
            except SQLAlchemyError:
                logging.getLogger(__name__).warning("Notification queue unavailable.")
            self.stop.wait(5)
