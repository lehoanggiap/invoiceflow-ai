import json
import os
import secrets
import time
from contextlib import contextmanager
from threading import Lock

from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from google.oauth2.credentials import Credentials
from oauthlib.oauth2 import OAuth2Error
from sqlalchemy import Column, Integer, LargeBinary, String
from sqlalchemy.orm import Session

from gmail import CALLBACK, SCOPES, Gmail, oauth_flow
from inbox import SYNC_ERRORS, Base, Inbox


class Mailbox(Base):
    __tablename__ = "gmail_connection"
    id = Column(Integer, primary_key=True)
    account = Column(String, nullable=False)
    encrypted = Column(LargeBinary, nullable=False)


class Connection:
    def __init__(self, engine, ingest, password):
        self.engine = engine
        self.ingest = ingest
        self.lock = Lock()
        self.pending = None
        self.inbox = None
        self.label = os.getenv("GMAIL_LABEL", "Invoices")
        key = os.getenv("GMAIL_ENCRYPTION_KEY")
        self.cipher = Fernet(key) if key else None
        self.enabled = bool(
            password
            and self.cipher
            and os.getenv("GOOGLE_CLIENT_ID")
            and os.getenv("GOOGLE_CLIENT_SECRET")
        )
        with Session(engine) as s:
            mailbox = s.get(Mailbox, 1)
            if mailbox:
                if not self.enabled:
                    raise RuntimeError(
                        "Restore the Gmail OAuth settings, encryption key and workspace password."
                    )
                self.start(mailbox.account)

    def start(self, account):
        self.inbox = Inbox(
            self.engine, self.ingest, account, self.label, self.open_client
        )
        self.inbox.thread.start()

    @contextmanager
    def open_client(self):
        with Session(self.engine) as s:
            stored = self.cipher.decrypt(s.get(Mailbox, 1).encrypted)
        info = json.loads(stored)
        info.update(
            client_id=os.environ["GOOGLE_CLIENT_ID"],
            client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        )
        credentials = Credentials.from_authorized_user_info(info, SCOPES)
        client = Gmail(credentials)
        try:
            yield client
        finally:
            client.session.close()
            if (
                credentials.token != info.get("token")
                or credentials.refresh_token != info["refresh_token"]
            ):
                with Session(self.engine) as s, s.begin():
                    s.get(Mailbox, 1).encrypted = self.encrypt(credentials)

    def encrypt(self, credentials):
        return self.cipher.encrypt(
            credentials.to_json(strip=["client_secret", "client_id"]).encode()
        )

    def begin(self, response):
        with self.lock:
            if not self.enabled or self.inbox:
                raise HTTPException(409, "Gmail connection unavailable.")
            flow = oauth_flow()
            url, state = flow.authorization_url(access_type="offline", prompt="consent")
            nonce = secrets.token_urlsafe()
            self.pending = (time.monotonic() + 600, state, nonce, flow)
            response.set_cookie(
                "gmail_login",
                nonce,
                max_age=600,
                path=CALLBACK,
                httponly=True,
                secure=flow.redirect_uri.startswith("https:"),
                samesite="lax",
            )
            return {"url": url}

    def finish(self, state, cookie, code):
        with self.lock:
            if not self.pending or self.inbox:
                raise HTTPException(400, "Start a new Gmail connection.")
            expires, expected, nonce, flow = self.pending
            if (
                time.monotonic() >= expires
                or not secrets.compare_digest(expected.encode(), state.encode())
                or not secrets.compare_digest(nonce.encode(), cookie.encode())
            ):
                raise HTTPException(400, "Invalid or expired Gmail connection.")
            self.pending = None
            response = RedirectResponse("/?gmail=failed", status_code=303)
            response.delete_cookie("gmail_login", path=CALLBACK)
            response.headers["Referrer-Policy"] = "no-referrer"
            if not code:
                return response
            try:
                flow.fetch_token(code=code, timeout=30)
                credentials = flow.credentials
                if not credentials.refresh_token:
                    return response
                client = Gmail(credentials)
                try:
                    account = client.get("/profile")["emailAddress"]
                finally:
                    client.session.close()
                with Session(self.engine) as s, s.begin():
                    s.add(
                        Mailbox(
                            id=1, account=account, encrypted=self.encrypt(credentials)
                        )
                    )
                self.start(account)
                response.headers["location"] = "/"
            except (*SYNC_ERRORS, OAuth2Error, Warning):
                return response
            return response

    def disconnect(self):
        with self.lock:
            self.pending = None
            if self.inbox:
                self.inbox.close()
                with Session(self.engine) as s, s.begin():
                    s.delete(s.get(Mailbox, 1))
                self.inbox = None
            return {"disconnected": True}
