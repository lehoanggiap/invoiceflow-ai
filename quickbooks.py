import json
import os
import re
import secrets
import time
from decimal import Decimal
from threading import Lock
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import Column, Integer, LargeBinary, String
from sqlalchemy.orm import Session

from inbox import Base

CALLBACK = "/api/quickbooks/callback"
API = "https://sandbox-quickbooks.api.intuit.com/v3/company"
TOKEN = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"
AUTH = "https://appcenter.intuit.com/connect/oauth2"
ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, InvalidToken)


class Company(Base):
    __tablename__ = "quickbooks_company"
    id = Column(Integer, primary_key=True)
    realm = Column(String, nullable=False)
    name = Column(String, nullable=False)
    encrypted = Column(LargeBinary, nullable=False)


class Posting(Base):
    __tablename__ = "quickbooks_postings"
    invoice_id = Column(Integer, primary_key=True)
    realm = Column(String, nullable=False)
    expense = Column(String, nullable=False)
    request_id = Column(
        String, nullable=False, unique=True, default=lambda: str(uuid4())
    )
    remote_id = Column(String)
    error = Column(String)

    def status(self):
        return {"id": self.remote_id, "error": self.error, "realm": self.realm}


def literal(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class PostingError(Exception):
    pass


class Sandbox:
    def __init__(self, engine, password):
        self.engine = engine
        self.lock = Lock()
        self.pending = None
        self.client_id = os.getenv("QBO_CLIENT_ID")
        self.secret = os.getenv("QBO_CLIENT_SECRET")
        self.expense = os.getenv("QBO_EXPENSE_ACCOUNT_ID", "")
        self.redirect = os.getenv(
            "QBO_REDIRECT_URI", "http://localhost:8040" + CALLBACK
        )
        key = os.getenv("QBO_ENCRYPTION_KEY")
        self.cipher = Fernet(key) if key else None
        self.enabled = bool(
            password
            and self.client_id
            and self.secret
            and self.cipher
            and re.fullmatch("[0-9]+", self.expense)
        )
        with Session(engine) as s:
            if s.get(Company, 1) and not self.enabled:
                raise RuntimeError(
                    "Restore QuickBooks sandbox settings and workspace password."
                )

    def begin(self, response: Response):
        with self.lock, Session(self.engine) as s:
            if not self.enabled or s.get(Company, 1):
                raise HTTPException(409, "QuickBooks sandbox connection unavailable.")
            state, nonce = secrets.token_urlsafe(), secrets.token_urlsafe()
            self.pending = (state, nonce, time.monotonic() + 600)
            response.set_cookie(
                "qbo_login",
                nonce,
                max_age=600,
                path=CALLBACK,
                httponly=True,
                secure=self.redirect.startswith("https:"),
                samesite="lax",
            )
            return {
                "url": AUTH
                + "?"
                + urlencode(
                    {
                        "client_id": self.client_id,
                        "response_type": "code",
                        "scope": "com.intuit.quickbooks.accounting",
                        "redirect_uri": self.redirect,
                        "state": state,
                    }
                )
            }

    def token(self, **data):
        response = httpx.post(
            TOKEN,
            auth=(self.client_id, self.secret),
            headers={"Accept": "application/json"},
            data=data,
            timeout=15,
        )
        response.raise_for_status()
        body = response.json()
        return self.cipher.encrypt(
            json.dumps(
                {
                    "access": body["access_token"],
                    "refresh": body["refresh_token"],
                    "expires": time.time() + int(body["expires_in"]),
                }
            ).encode()
        )

    def finish(self, params, cookie):
        with self.lock:
            if not self.pending:
                raise HTTPException(400, "Restart QuickBooks authorization.")
            state, nonce, expires = self.pending
            if (
                time.monotonic() >= expires
                or not secrets.compare_digest(
                    state.encode(), params.get("state", "").encode()
                )
                or not secrets.compare_digest(nonce.encode(), cookie.encode())
            ):
                raise HTTPException(400, "Invalid or expired authorization.")
            self.pending = None
            response = RedirectResponse(
                "/?quickbooks=failed", 303, headers={"Referrer-Policy": "no-referrer"}
            )
            response.delete_cookie("qbo_login", path=CALLBACK)
            realm = params.get("realmId", "")
            if not params.get("code") or not re.fullmatch("[0-9]+", realm):
                return response
            try:
                encrypted = self.token(
                    grant_type="authorization_code",
                    code=params["code"],
                    redirect_uri=self.redirect,
                )
                access = json.loads(self.cipher.decrypt(encrypted))["access"]
                with self.client(realm, access) as api:
                    info = self.read(api.get("companyinfo/" + realm))["CompanyInfo"]
                    account = self.read(api.get("account/" + self.expense))["Account"]
                    if (
                        not account["Active"]
                        or account["AccountType"] != "Expense"
                        or info.get("Country") != "US"
                    ):
                        return response
                with Session(self.engine) as s, s.begin():
                    s.add(
                        Company(
                            id=1,
                            realm=realm,
                            name=info["CompanyName"],
                            encrypted=encrypted,
                        )
                    )
                response.headers["location"] = "/"
            except ERRORS:
                return response
            return response

    def disconnect(self):
        with self.lock, Session(self.engine) as s, s.begin():
            self.pending = None
            company = s.get(Company, 1)
            if company:
                s.delete(company)
            return {"disconnected": True}

    def client(self, realm, access):
        return httpx.Client(
            base_url=f"{API}/{realm}/",
            headers={"Authorization": "Bearer " + access, "Accept": "application/json"},
            timeout=15,
        )

    def read(self, response):
        response.raise_for_status()
        body = response.json()
        if "Fault" in body:
            raise ValueError("QuickBooks API fault")
        return body

    def access(self, realm):
        with Session(self.engine) as s, s.begin():
            company = s.get(Company, 1)
            if not company or company.realm != realm:
                raise PostingError("Reconnect the original sandbox company.")
            token = json.loads(self.cipher.decrypt(company.encrypted))
            if token["expires"] <= time.time() + 90:
                company.encrypted = self.token(
                    grant_type="refresh_token", refresh_token=token["refresh"]
                )
                token = json.loads(self.cipher.decrypt(company.encrypted))
            return token["access"]

    def queue(self, s, bill):
        company = s.get(Company, 1)
        if not company:
            return False
        s.add(Posting(invoice_id=bill.id, realm=company.realm, expense=self.expense))
        return True

    def post(self, invoice_id, data):
        with self.lock, Session(self.engine) as s, s.begin():
            job = s.get(Posting, invoice_id, with_for_update=True)
            if not job:
                raise HTTPException(409, "No sandbox posting for this invoice.")
            if job.remote_id:
                return
            try:
                with self.client(job.realm, self.access(job.realm)) as api:
                    job.remote_id = self.create_bill(api, job, data)
                    job.error = None
            except PostingError as exc:
                job.error = str(exc)
            except ERRORS:
                job.error = "Sandbox request failed. Check the connection and retry."

    def query(self, api, entity, condition):
        body = self.read(
            api.get(
                "query", params={"query": f"SELECT * FROM {entity} WHERE {condition}"}
            )
        )
        return body["QueryResponse"].get(entity, [])

    def create_bill(self, api, job, data):
        if data["currency"] != "USD":
            raise PostingError("Only USD bills are supported in this sandbox.")
        supplier = data["supplier"].strip()
        vendors = self.query(
            api, "Vendor", "DisplayName = " + literal(supplier) + " AND Active = true"
        )
        if (
            len(vendors) != 1
            or vendors[0]["DisplayName"].strip().casefold() != supplier.casefold()
        ):
            raise PostingError(
                "Match the supplier to one active sandbox vendor by display name, then retry."
            )
        vendor = vendors[0]
        if vendor.get("CurrencyRef", {}).get("value", "USD") != "USD":
            raise PostingError("Vendor currency must be USD.")
        number = data["number"].strip()
        marker = "InvoiceFlow " + job.request_id
        for bill in self.query(api, "Bill", "DocNumber = " + literal(number)):
            if bill["VendorRef"]["value"] == vendor["Id"]:
                if bill.get("PrivateNote") == marker:
                    return bill["Id"]
                raise PostingError(
                    "This vendor already has a bill with that number. Check QuickBooks."
                )

        def line(description, amount):
            return {
                "Description": description,
                "Amount": float(amount),
                "DetailType": "AccountBasedExpenseLineDetail",
                "AccountBasedExpenseLineDetail": {"AccountRef": {"value": job.expense}},
            }

        lines = [
            line(item["description"], Decimal(item["unit_price"]) * item["quantity"])
            for item in data["items"]
        ]
        if Decimal(data["tax"]):
            lines.append(line("Invoice tax", Decimal(data["tax"])))
        payload = {
            "VendorRef": {"value": vendor["Id"]},
            "DocNumber": number,
            "TxnDate": data["issued"],
            "DueDate": data["due"],
            "PrivateNote": marker,
            "Line": lines,
        }
        result = self.read(
            api.post("bill", params={"requestid": job.request_id}, json=payload)
        )["Bill"]
        return result["Id"]
