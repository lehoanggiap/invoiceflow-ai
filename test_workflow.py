from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import main
from documents import render, sample
from providers import Extraction, extract


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("INVOICE_PROVIDER", "labels")
    monkeypatch.setenv("DEMO", "1")
    monkeypatch.setenv("NOTIFICATION_MODE", "off")
    monkeypatch.delenv("QBO_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("GMAIL_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("INVOICEFLOW_PASSWORD", raising=False)
    monkeypatch.delenv("INVOICEFLOW_MANAGER_PASSWORD", raising=False)
    schema = "test_" + uuid4().hex
    engine = main.engine
    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    monkeypatch.setattr(
        main, "engine", engine.execution_options(schema_translate_map={None: schema})
    )
    try:
        with TestClient(main.app) as c:
            yield c
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


def test_upload(client):
    url = "/api/invoices"

    def upload(pdf):
        return client.post(url, files={"file": ("invoice.pdf", pdf)})

    assert upload(b"bad").status_code == 422
    pdf = client.get("/api/sample").content
    r = upload(pdf)
    assert r.status_code == 201
    assert upload(pdf).status_code == 409
    assert upload(pdf + b"\n").status_code == 409
    first = client.get("/api/dashboard").json()["invoices"][0]
    assert first["status"] == "Ready"
    path = f"{url}/{r.json()}?version=1&approve=true"
    assert client.put(path, json=first).status_code == 200
    assert client.put(path, json=first).status_code == 409
    assert client.get("/api/dashboard").json()["events"][0]["action"] == "Approved"


def test_review(client):
    b = client.get("/api/dashboard").json()["invoices"][0]
    path = f"/api/invoices/{b['id']}?version=1"
    assert client.put(path + "&approve=true", json=b).status_code == 422
    b["total"] = "2420.00"
    assert client.put(path + "&approve=true", json=b).status_code == 422
    b["tax"] = "20.00"
    assert client.put(path, json=b).status_code == 200
    assert client.put(path, json=b).status_code == 409
    assert client.put(path[:-1] + "2&approve=true", json=b).status_code == 200


def test_generated_pdfs(monkeypatch):
    monkeypatch.setenv("INVOICE_PROVIDER", "labels")
    for n in range(100):
        d = sample(n)
        assert extract(render(d))[0] == d


def test_qwen_default_and_fallback(monkeypatch):
    import httpx

    from providers import OpenAIAdapter

    monkeypatch.delenv("INVOICE_PROVIDER", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setattr(
        OpenAIAdapter, "extract", lambda *_: pytest.fail("unexpected cloud call")
    )
    d = sample(0)

    def fake(url, **kwargs):
        assert url.startswith("http://127.0.0.1:")
        payload = kwargs["json"]
        assert payload["messages"][0]["images"][0].startswith("iVBOR")
        assert "document_type" in payload["format"]["properties"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "message": {
                    "content": Extraction(
                        document_type="invoice", invoice=d
                    ).model_dump_json()
                }
            },
        )

    monkeypatch.setattr(httpx, "post", fake)
    assert extract(render(d)) == (d, "qwen3-vl:4b-instruct")

    def down(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "post", down)
    assert extract(render(d)) == (d, "Local parser")


def test_openai_explicit(monkeypatch):
    from unittest.mock import Mock

    import openai

    monkeypatch.setenv("INVOICE_PROVIDER", "openai")
    client = Mock()
    monkeypatch.setattr(openai, "OpenAI", client)
    parse = client.return_value.responses.parse
    d = sample(1)
    parse.return_value.output_parsed = Extraction(document_type="invoice", invoice=d)
    assert extract(render(d)) == (d, "OpenAI")
    assert parse.call_args.kwargs["store"] is False


def test_gmail(client, monkeypatch):
    import base64

    from gmail import Gmail
    from inbox import Inbox

    def encoded(i):
        return base64.urlsafe_b64encode(render(sample(i))).decode().rstrip("=")

    inbox = Inbox(main.engine, main.ingest, "test@example.org", "Invoices", None)
    gmail = object.__new__(Gmail)
    calls = []

    def get(path, **params):
        calls.append(path)
        if path == "/profile":
            return {"historyId": "10"}
        if path == "/history":
            return {"historyId": "11"}
        if path == "/labels":
            return {"labels": [{"name": "Invoices", "id": "L"}]}
        if path == "/messages":
            assert params["labelIds"] == "L"
            if params["pageToken"]:
                return {"messages": [{"id": "b"}]}
            return {"messages": [{"id": "a"}], "nextPageToken": "p"}
        if path == "/messages/b":
            return {
                "labelIds": ["L"],
                "internalDate": "1000",
                "payload": {"mimeType": "text/plain"},
            }
        if path == "/messages/a":
            return {
                "labelIds": ["L"],
                "internalDate": "1000",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "vendor@example.org"},
                        {"name": "Subject", "value": "Billing"},
                    ],
                    "parts": [
                        {
                            "parts": [
                                {
                                    "partId": "1",
                                    "filename": "a.PDF",
                                    "body": {"data": encoded(-1)},
                                },
                                {
                                    "partId": "2",
                                    "mimeType": "application/pdf",
                                    "body": {"attachmentId": "remote"},
                                },
                                {"partId": "3", "mimeType": "image/png"},
                            ]
                        }
                    ],
                },
            }
        assert path == "/messages/a/attachments/remote"
        if calls.count(path) <= 3:
            raise OSError("offline")
        return {"data": encoded(31)}

    monkeypatch.setattr(gmail, "get", get)
    for _ in range(4):
        inbox.sync(gmail)
        assert inbox.status["failed"] == 1
    assert calls.count("/messages/a") == 3
    assert calls.count("/messages/b") == 1
    inbox.sync(gmail, retry=True)
    inbox.sync(gmail)
    assert inbox.status["failed"] == 0
    assert calls.count("/messages/a") == 4
    imported = [
        b for b in client.get("/api/dashboard").json()["invoices"] if b["email"]
    ]
    assert len(imported) == 2
    assert imported[-1]["email"] == {
        "sender": "vendor@example.org",
        "subject": "Billing",
        "filename": "a.PDF",
        "message_id": "a",
        "received": "1970-01-01T00:00:01+00:00",
    }
    assert (
        client.post(
            "/api/invoices", files={"file": ("a.pdf", render(sample(-1)))}
        ).status_code
        == 409
    )


def test_sync_auth(client, monkeypatch):
    from inbox import Inbox

    assert client.post("/api/gmail/sync").status_code == 409
    inbox = Inbox(main.engine, main.ingest, "test@example.org", "Invoices", None)
    inbox.status["running"] = False
    monkeypatch.setattr(main.app.state.connection, "inbox", inbox)
    monkeypatch.setattr(main.app.state, "password", "test")
    assert client.get("/api/dashboard").status_code == 401
    client.auth = ("invoiceflow", "test")
    assert client.get("/api/dashboard").json()["gmail"]["label"] == "Invoices"
    assert client.post("/api/gmail/sync").status_code == 403
    assert (
        client.post("/api/gmail/sync", headers={"X-InvoiceFlow": "1"}).status_code
        == 202
    )
    assert inbox.wake.is_set()
    main.app.state.connection.inbox = None


def test_background_sync(client, monkeypatch):
    from threading import Event
    from unittest.mock import Mock

    import inbox

    checked = Event()
    gmail = Mock()
    gmail.label_id.return_value = "L"
    gmail.discover.return_value = "12"
    gmail.close.side_effect = checked.set
    from contextlib import closing

    worker = inbox.Inbox(
        main.engine, main.ingest, "test@example.org", "Invoices", lambda: closing(gmail)
    )
    worker.thread.start()
    try:
        assert checked.wait(3)
        checked.clear()
        worker.wake.set()
        assert checked.wait(3)
    finally:
        worker.close()
    assert gmail.discover.call_count == 2
    assert worker.status["checked"]
    assert not worker.status["error"]


def test_history_recovery(client, monkeypatch):
    from requests import HTTPError, Response

    from gmail import Gmail
    from inbox import Inbox

    worker = Inbox(main.engine, main.ingest, "test@example.org", "Invoices", None)
    gmail = object.__new__(Gmail)
    calls = []

    def get(path, **params):
        calls.append(path)
        if path == "/labels":
            return {"labels": [{"name": "Invoices", "id": "L"}]}
        if path == "/profile":
            return {"historyId": "100" if calls.count(path) == 1 else "200"}
        if path == "/messages":
            return {"messages": [{"id": "old"}]}
        if path == "/history":
            assert params["labelId"] == "L"
            if params["startHistoryId"] == "150":
                response = Response()
                response.status_code = 404
                raise HTTPError(response=response)
            assert params["startHistoryId"] == "100"
            if not params["pageToken"]:
                return {
                    "history": [{"messagesAdded": [{"message": {"id": "new"}}]}],
                    "nextPageToken": "next",
                    "historyId": "150",
                }
            if calls.count(path) == 2:
                raise OSError("interrupted")
            return {
                "historyId": "150",
                "history": [
                    {
                        "labelsAdded": [
                            {"labelIds": ["L"], "message": {"id": mid}}
                            for mid in ("old", "later", "removed")
                        ]
                    }
                ],
            }
        return {
            "internalDate": "1000",
            "payload": {},
            "labelIds": [] if path.endswith("/removed") else ["L"],
        }

    monkeypatch.setattr(gmail, "get", get)
    worker.sync(gmail)
    with pytest.raises(OSError):
        worker.sync(gmail)
    worker.sync(gmail)
    assert calls.count("/messages") == 1
    worker.sync(gmail)
    assert calls.count("/messages") == 2
    for mid in ("old", "new", "later", "removed"):
        assert calls.count("/messages/" + mid) == 1


def test_job_migration(client):
    from sqlalchemy.orm import Session

    from inbox import MailJob, init_database

    schema = main.engine.get_execution_options()["schema_translate_map"][None]
    with main.engine.begin() as conn:
        conn.execute(
            text(f"ALTER TABLE {schema}.mail_jobs RENAME COLUMN message_id TO message")
        )
        conn.execute(text(f"DROP INDEX {schema}.ix_mail_jobs_account_state"))
        conn.execute(
            text(
                f"INSERT INTO {schema}.mail_jobs (account,message,state) VALUES ('account','abc','done')"
            )
        )
    init_database(main.engine)
    init_database(main.engine)
    with Session(main.engine) as s:
        assert s.get(MailJob, ("account", "abc")).state == "done"


def test_web_oauth(client, monkeypatch):
    import json
    from urllib.parse import parse_qs, urlparse

    import requests
    from cryptography.fernet import Fernet
    from sqlalchemy.orm import Session

    from connection import Connection, Mailbox
    from gmail import CALLBACK, ROOT, SCOPES
    from inbox import Inbox

    assert client.post("/api/gmail/connect").status_code == 409
    key = Fernet.generate_key()
    monkeypatch.setenv("GMAIL_ENCRYPTION_KEY", key.decode())
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client.example")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.delenv("GMAIL_REDIRECT_URI", raising=False)
    monkeypatch.setattr(main.app.state, "password", "test")
    connection = Connection(main.engine, main.ingest, "test")
    main.app.state.connection = connection
    client.auth = ("invoiceflow", "test")
    client.headers["X-InvoiceFlow"] = "1"

    def begin():
        result = client.post("/api/gmail/connect")
        params = parse_qs(urlparse(result.json()["url"]).query)
        assert params["redirect_uri"] == ["http://127.0.0.1:8040" + CALLBACK]
        assert params["scope"] == SCOPES
        assert params["code_challenge_method"] == ["S256"]
        assert params["access_type"] == ["offline"]
        return params["state"][0]

    state = begin()
    assert (
        client.get(CALLBACK, params={"state": "wrong", "code": "x"}).status_code == 400
    )
    assert (
        client.get(
            CALLBACK,
            params={"state": state, "error": "access_denied"},
            follow_redirects=False,
        ).headers["location"]
        == "/?gmail=failed"
    )
    state = begin()
    calls = []

    def send(self, request, **kwargs):
        calls.append(request.url)
        response = requests.Response()
        response.status_code = 200
        response.request = request
        response.url = request.url
        if request.url == "https://oauth2.googleapis.com/token":
            if "grant_type=authorization_code" in str(request.body):
                assert "code_verifier" in str(request.body)
                data = {
                    "access_token": "first_token",
                    "refresh_token": "refresh_value",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": SCOPES[0],
                }
            else:
                assert "refresh_token=refresh_value" in str(request.body)
                data = {
                    "access_token": "second_token",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                }
        else:
            assert request.url == ROOT + "/profile"
            data = {"emailAddress": "billing@example.org"}
        response._content = json.dumps(data).encode()
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    monkeypatch.setattr(Inbox, "run", lambda self: None)
    params = {"state": state, "code": "abc"}
    result = client.get(CALLBACK, params=params, follow_redirects=False)
    assert result.headers["location"] == "/"
    assert client.get(CALLBACK, params=params).status_code == 400
    assert (
        client.get("/api/dashboard").json()["gmail"]["account"] == "billing@example.org"
    )
    connection.inbox.close()
    restored = Connection(main.engine, main.ingest, "test")
    main.app.state.connection = restored
    with restored.open_client() as gmail:
        from datetime import datetime

        assert gmail.session.credentials.token == "first_token"
        gmail.session.credentials.expiry = datetime(2000, 1, 1)
        gmail.get("/profile")
    with Session(main.engine) as session:
        encrypted = session.get(Mailbox, 1).encrypted
        assert b"refresh_value" not in encrypted
        info = json.loads(Fernet(key).decrypt(encrypted))
        assert info["token"] == "second_token"
        assert info["refresh_token"] == "refresh_value"
    assert client.post("/api/gmail/disconnect").status_code == 200
    with Session(main.engine) as session:
        assert session.get(Mailbox, 1) is None


@pytest.mark.parametrize(
    ("heading", "category"),
    [("RECEIPT", "receipt"), ("QUOTATION", "quote"), ("CREDIT NOTE", "credit note")],
)
def test_non_invoice(client, heading, category):
    import io

    from reportlab.pdfgen.canvas import Canvas

    buf = io.BytesIO()
    canvas = Canvas(buf)
    canvas.drawString(40, 700, heading)
    canvas.drawString(40, 660, "Invoice: INV-202")
    canvas.save()
    before = client.get("/api/dashboard").json()
    response = client.post("/api/invoices", files={"file": ("doc.pdf", buf.getvalue())})
    assert response.status_code == 422
    assert category in response.json()["detail"]
    assert (
        main.ingest(buf.getvalue(), {"message_id": "id", "filename": "doc.pdf"}) is None
    )
    after = client.get("/api/dashboard").json()
    assert after["invoices"] == before["invoices"]
    assert after["events"][0]["action"] == "Gmail skipped · " + category
    assert after["events"][0]["bill"] is None


@pytest.mark.parametrize(
    ("kind", "detail"),
    [("credit_note", "credit note"), ("unknown", "Extraction failed")],
)
def test_ai_classification(client, monkeypatch, kind, detail):
    import httpx

    monkeypatch.setenv("INVOICE_PROVIDER", "qwen")
    calls = []

    def fake(url, **kwargs):
        calls.append(url)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "message": {
                    "content": Extraction(
                        document_type=kind, invoice=None
                    ).model_dump_json()
                }
            },
        )

    monkeypatch.setattr(httpx, "post", fake)
    response = client.post("/api/invoices", files={"file": ("pdf", render(sample(-1)))})
    assert response.status_code == 422
    assert detail in response.json()["detail"]
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["timeout", "vendor", "duplicate", "lost_response"])
def test_quickbooks_sandbox(client, monkeypatch, failure):
    import json
    from urllib.parse import parse_qs, urlparse

    import httpx
    from cryptography.fernet import Fernet
    from sqlalchemy.orm import Session

    import quickbooks as qb

    assert client.post("/api/quickbooks/connect").status_code == 409
    monkeypatch.setenv("QBO_CLIENT_ID", "dev")
    monkeypatch.setenv("QBO_CLIENT_SECRET", "secret")
    monkeypatch.setenv("QBO_EXPENSE_ACCOUNT_ID", "42")
    monkeypatch.setenv("QBO_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("QBO_REDIRECT_URI", raising=False)
    monkeypatch.setattr(main.app.state, "password", "test")
    sandbox = qb.Sandbox(main.engine, "test")
    monkeypatch.setattr(main.app.state, "sandbox", sandbox)
    client.auth = ("invoiceflow", "test")
    assert client.post("/api/quickbooks/connect").status_code == 403
    client.headers["X-InvoiceFlow"] = "1"
    url = client.post("/api/quickbooks/connect").json()["url"]
    params = parse_qs(urlparse(url).query)
    assert params["scope"] == ["com.intuit.quickbooks.accounting"]
    assert params["redirect_uri"] == ["http://localhost:8040" + qb.CALLBACK]
    posts = []
    tokens = []
    existing = []

    def handle(self, request):
        if str(request.url) == qb.TOKEN:
            tokens.append(request.content)
            return httpx.Response(
                200,
                json={
                    "access_token": "token" + str(len(tokens)),
                    "refresh_token": "refresh" + str(len(tokens)),
                    "expires_in": 1 if len(tokens) == 1 else 3600,
                },
            )
        assert str(request.url).startswith(
            "https://sandbox-quickbooks.api.intuit.com/v3/company/123/"
        )
        path = request.url.path
        if path.endswith("/companyinfo/123"):
            return httpx.Response(
                200,
                json={
                    "CompanyInfo": {"Country": "US", "CompanyName": "Example Sandbox"}
                },
            )
        if path.endswith("/account/42"):
            return httpx.Response(
                200, json={"Account": {"AccountType": "Expense", "Active": True}}
            )
        assert request.headers["authorization"] == "Bearer token2"
        if path.endswith("/query"):
            query = request.url.params["query"]
            if "FROM Vendor" in query:
                assert "DisplayName = 'Meridian Office'" in query
                vendors = (
                    []
                    if failure == "vendor"
                    else [{"Id": "10", "DisplayName": "Meridian Office"}]
                )
                return httpx.Response(200, json={"QueryResponse": {"Vendor": vendors}})
            assert "FROM Bill WHERE DocNumber = 'INV-4087'" in query
            if failure == "duplicate":
                return httpx.Response(
                    200,
                    json={
                        "QueryResponse": {
                            "Bill": [{"Id": "7", "VendorRef": {"value": "10"}}]
                        }
                    },
                )
            return httpx.Response(200, json={"QueryResponse": {"Bill": existing}})
        assert path.endswith("/bill") and request.method == "POST"
        payload = json.loads(request.content)
        posts.append((request.url.params["requestid"], payload))
        assert payload["VendorRef"] == {"value": "10"}
        assert payload["DueDate"] == sample(-1).due
        assert [line["Amount"] for line in payload["Line"]] == [1000, 50]
        assert (
            payload["Line"][0]["AccountBasedExpenseLineDetail"]["AccountRef"]["value"]
            == "42"
        )
        if failure == "lost_response":
            existing.append(dict(payload, Id="1234"))
        if len(posts) == 1:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json={"Bill": {"Id": "1234"}})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    callback = {"state": "bad", "code": "code", "realmId": "123"}
    assert client.get(qb.CALLBACK, params=callback).status_code == 400
    callback["state"] = params["state"][0]
    result = client.get(qb.CALLBACK, params=callback, follow_redirects=False)
    assert result.headers["location"] == "/"
    assert client.get(qb.CALLBACK, params=callback).status_code == 400
    assert (
        client.get("/api/dashboard").json()["quickbooks"]["company"]
        == "Example Sandbox"
    )
    invoice = client.post(
        "/api/invoices", files={"file": ("doc.pdf", render(sample(-1)))}
    ).json()
    path = f"/api/invoices/{invoice}"
    retry = path + "/quickbooks"
    assert client.post(retry).status_code == 409
    assert (
        client.put(
            path + "?version=1&approve=true", json=sample(-1).model_dump()
        ).status_code
        == 200
    )
    row = client.get("/api/dashboard").json()["invoices"][0]
    assert row["status"] == "Approved"
    assert row["posting"]["error"]
    assert b"refresh_token=refresh1" in tokens[-1]
    with Session(main.engine) as s:
        encrypted = s.get(qb.Company, 1).encrypted
        assert b"refresh2" not in encrypted
        assert json.loads(sandbox.cipher.decrypt(encrypted))["refresh"] == "refresh2"
    assert client.post(retry).status_code == 200
    assert client.post(retry).status_code == 200
    row = client.get("/api/dashboard").json()["invoices"][0]
    if failure in ("vendor", "duplicate"):
        assert not posts
        assert row["posting"]["error"]
    else:
        assert row["posting"]["id"] == "1234"
        assert not row["posting"]["error"]
        if failure == "timeout":
            assert len(posts) == 2 and posts[0] == posts[1]
        else:
            assert len(posts) == 1
    assert client.post("/api/quickbooks/disconnect").status_code == 200
    assert not client.get("/api/dashboard").json()["quickbooks"]["company"]


def test_manager_limit_and_policy_version(client, monkeypatch):
    url = "/api/approval-rules"
    rules = client.get("/api/dashboard").json()["rules"]
    assert not rules["automatic"]
    manager = {"X-Manager-Password": "manager"}
    assert client.put(url, json=rules, headers=manager).status_code == 403
    monkeypatch.setattr(main.app.state, "manager_password", "manager")
    assert client.put(url, json=rules).status_code == 403
    assert (
        client.put(
            url,
            json={**rules, "automatic": True, "manager_above": "1"},
            headers=manager,
        ).status_code
        == 422
    )
    rules["manager_above"] = "1049.99"
    assert client.put(url, json=rules, headers=manager).status_code == 200
    assert client.put(url, json=rules, headers=manager).status_code == 409
    invoice = client.post(
        "/api/invoices", files={"file": ("invoice.pdf", render(sample(-1)))}
    ).json()
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["rules"]["version"] == 2
    assert dashboard["events"][1]["number"] == "Approval rules"
    bill = dashboard["invoices"][0]
    assert bill["manager_required"]
    bill["manager_required"] = False
    path = f"/api/invoices/{invoice}?version=1&approve=true"
    assert client.put(path, json=bill).status_code == 403
    assert (
        client.put(path, json=bill, headers={"X-Manager-Password": "wrong"}).status_code
        == 403
    )
    assert (
        client.put(path, json={**bill, "total": "1"}, headers=manager).status_code
        == 422
    )
    assert client.put(path, json=bill, headers=manager).status_code == 200
    assert (
        client.get("/api/dashboard").json()["events"][0]["action"] == "Manager approved"
    )


@pytest.mark.parametrize("email", [True, False])
def test_auto_approval_checks_and_posting(client, monkeypatch, email):
    from unittest.mock import Mock

    from sqlalchemy.orm import Session

    import quickbooks as qb

    monkeypatch.setattr(main.app.state, "manager_password", "manager")
    rules = client.get("/api/dashboard").json()["rules"]
    rules.update(automatic=True, auto_below="1100")
    assert (
        client.put(
            "/api/approval-rules", json=rules, headers={"X-Manager-Password": "manager"}
        ).status_code
        == 200
    )
    post = Mock()
    monkeypatch.setattr(main.app.state.sandbox, "post", post)
    with Session(main.engine) as s, s.begin():
        s.add(qb.Company(id=1, realm="123", name="Test", encrypted=b"test"))
    d = sample(-1)
    d.number = "INVALID"
    d.tax = "1"
    main.ingest(render(d))
    assert (
        client.get("/api/dashboard").json()["invoices"][0]["status"] == "Needs review"
    )
    post.assert_not_called()
    d = sample(-1)
    if email:
        invoice = main.ingest(
            render(d), {"filename": "sample.pdf", "message_id": "abc"}
        )
    else:
        invoice = client.post(
            "/api/invoices", files={"file": ("sample.pdf", render(d))}
        ).json()
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["invoices"][0]["status"] == "Approved"
    assert dashboard["invoices"][0]["posting"]["realm"] == "123"
    assert dashboard["events"][0]["action"].startswith("Auto-approved")
    post.assert_called_once_with(invoice, d.model_dump())
    d.number = "REUSED"
    main.ingest(render(d))
    assert client.get("/api/dashboard").json()["invoices"][0]["match"] == "In use"
    post.assert_called_once()


def test_approval_boundaries():
    from approvals import Rules

    rules = Rules(automatic=True)
    d = sample(-1)
    d.total = "499.99"
    assert rules.can_automate(d)
    d.total = "500"
    assert not rules.can_automate(d)
    d.total = "5000"
    assert not rules.needs_manager(d)
    d.total = "5000.01"
    assert rules.needs_manager(d)
    d.currency = "EUR"
    d.total = "5"
    assert rules.needs_manager(d) and not rules.can_automate(d)


@pytest.fixture
def mailer(client, monkeypatch):
    from notifications import Notifications

    for key, value in {
        "NOTIFICATION_MODE": "smtp",
        "SMTP_FROM": "alerts@example.test",
        "SMTP_HOST": "localhost",
        "SMTP_USER": "test",
        "SMTP_PASSWORD": "example",
        "ACCOUNTING_EMAIL": "ap@example.test",
        "MANAGER_EMAIL": "manager@example.test",
        "INVOICEFLOW_URL": "https://review.example.test",
    }.items():
        monkeypatch.setenv(key, value)
    mail = Notifications(main.engine, main.lookup_invoice)
    monkeypatch.setattr(main.app.state, "mail", mail)
    return mail


def test_notification_routes(client, mailer, monkeypatch):
    import smtplib
    from contextlib import nullcontext
    from unittest.mock import Mock

    smtp = Mock()
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **kw: nullcontext(smtp))
    d = sample(-1)
    d.tax = "0"
    invoice = main.ingest(render(d), {"message_id": "m", "filename": "invoice.pdf"})
    assert mailer.deliver_one()
    smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("test", "example")
    message = smtp.send_message.call_args.args[0]
    assert str(message["To"]) == "ap@example.test"
    assert "Review required" in message["Subject"]
    assert "Line items plus tax" in message.get_content()
    assert f"https://review.example.test/?invoice={invoice}" in message.get_content()
    assert not list(message.iter_attachments())
    path = f"/api/invoices/{invoice}"
    assert client.put(path + "?version=1", json=d.model_dump()).status_code == 200
    assert not mailer.deliver_one()
    d.tax = "50.00"
    assert client.put(path + "?version=2", json=d.model_dump()).status_code == 200
    assert mailer.deliver_one()
    assert "Approval required" in smtp.send_message.call_args.args[0]["Subject"]
    monkeypatch.setattr(main.app.state, "manager_password", "manager")
    rules = client.get("/api/dashboard").json()["rules"]
    rules.update(manager_above="1000")
    assert (
        client.put(
            "/api/approval-rules", json=rules, headers={"X-Manager-Password": "manager"}
        ).status_code
        == 200
    )
    assert mailer.deliver_one()
    msg = smtp.send_message.call_args.args[0]
    assert str(msg["To"]) == "manager@example.test"
    assert "Manager approval required" in msg["Subject"]
    assert not mailer.deliver_one()
    assert smtp.send_message.call_count == 3


def test_notification_retries(client, mailer, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import Mock

    from sqlalchemy.orm import Session

    from notifications import Notification, Notifications

    invoice = main.ingest(render(sample(-1)))
    send = Mock(side_effect=OSError("offline"))
    monkeypatch.setattr(mailer, "send", send)
    for i in range(3):
        if i:
            with Session(main.engine) as s, s.begin():
                s.get(Notification, invoice).due = datetime.now(UTC)
        assert mailer.deliver_one()
        assert not mailer.deliver_one()
    assert len({str(c.args[0]["Message-ID"]) for c in send.call_args_list}) == 1
    assert (
        client.get("/api/dashboard").json()["invoices"][0]["notification"]["state"]
        == "failed"
    )
    path = f"/api/invoices/{invoice}/retry-email"
    assert client.post(path).status_code == 200
    assert client.post(path).status_code == 409
    restarted = Notifications(main.engine, main.lookup_invoice)
    monkeypatch.setattr(restarted, "send", Mock())
    assert restarted.deliver_one()
    assert (
        client.get("/api/dashboard").json()["invoices"][0]["notification"]["state"]
        == "sent"
    )


def test_no_email_after_approval(client, mailer, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda *_: pytest.fail("unexpected message"))
    d = sample(-1)
    invoice = main.ingest(render(d))
    assert (
        client.put(
            f"/api/invoices/{invoice}?version=1&approve=true", json=d.model_dump()
        ).status_code
        == 200
    )
    assert not mailer.deliver_one()


def test_auto_approval_and_rollback_no_mail(client, mailer, monkeypatch):
    from sqlalchemy.orm import Session

    from notifications import Notification

    monkeypatch.setattr(main.app.state, "manager_password", "manager")
    rules = client.get("/api/dashboard").json()["rules"]
    rules.update(automatic=True, auto_below="1200")
    assert (
        client.put(
            "/api/approval-rules", json=rules, headers={"X-Manager-Password": "manager"}
        ).status_code
        == 200
    )
    main.ingest(render(sample(-1)))
    with Session(main.engine) as s:
        bill = s.get(main.Bill, 1)
        info = main.review(s, bill)
        info["status"] = "Ready"
        mailer.queue(s, info)
        s.flush()
        s.rollback()
    with Session(main.engine) as s:
        assert not s.query(Notification).count()


def test_preview_cannot_send_and_worker_resumes(client, mailer, monkeypatch):
    from threading import Event

    from notifications import Notifications

    invoice = main.ingest(render(sample(-1)))
    monkeypatch.setenv("NOTIFICATION_MODE", "preview")
    preview = Notifications(main.engine, main.lookup_invoice)
    monkeypatch.setattr(
        preview, "send", lambda *_: pytest.fail("preview attempted delivery")
    )
    assert not preview.deliver_one()
    main.app.state.mail = preview
    row = client.get("/api/dashboard").json()["invoices"][0]
    assert row["notification"]["state"] == "preview"
    assert row["notification"]["to"] == "ap@example.test"
    assert f"?invoice={invoice}" in row["notification"]["body"]
    delivered = Event()
    monkeypatch.setattr(mailer, "send", lambda msg: delivered.set())
    mailer.worker.start()
    try:
        assert delivered.wait(3)
    finally:
        mailer.stop.set()
        mailer.worker.join(3)
    assert not mailer.worker.is_alive()
    assert not mailer.deliver_one()


def test_three_way_matching(client, mailer):
    doc = sample(10)

    def current():
        return next(
            b
            for b in client.get("/api/dashboard").json()["invoices"]
            if b["po"] == doc.po
        )

    b = current()
    path = f"/api/invoices/{b['id']}?version=1&approve=true"
    receive = f"/api/orders/{doc.po}/receipts"
    assert b["status"] == "Needs review"
    assert client.put(path, json=b).status_code == 422

    def deliver(ref, n):
        return client.post(receive, json={"reference": ref, "quantities": [n]})

    assert deliver("first", 1).json()["received"] == [1]
    assert deliver("FIRST", 1).status_code == 422
    for n in (3, -1, 0, 1.2):
        assert deliver("other", n).status_code == 422
    assert current()["notification"]["route"] == "Review required"
    assert client.put(path, json=b).status_code == 422
    assert deliver("next", 2).json()["received"] == [3]
    assert current()["status"] == "Ready"
    assert current()["notification"]["route"] == "Approval required"
    wrong = doc.model_copy(deep=True)
    wrong.items[0].quantity = 1
    wrong.items[0].unit_price = "2040.00"
    assert client.put(path, json=wrong.model_dump()).status_code == 422
    assert client.put(path, json=b).status_code == 200
    assert deliver("late", 1).status_code == 409


def test_concurrent_last_receipt(client):
    from concurrent.futures import ThreadPoolExecutor

    po = sample(3).po

    def submit(reference):
        return client.post(
            f"/api/orders/{po}/receipts",
            json={"reference": reference, "quantities": [1]},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(submit, ["a", "b"])) == [201, 422]
    order = next(
        o for o in client.get("/api/dashboard").json()["orders"] if o["po"] == po
    )
    assert order["received"] == [4]


def test_incomplete_delivery_blocks_auto_approval(client, monkeypatch):
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from receiving import Receipt

    with Session(main.engine) as s, s.begin():
        s.execute(delete(Receipt).where(Receipt.po == sample(-1).po))
    monkeypatch.setattr(main.app.state, "manager_password", "test")
    rules = client.get("/api/dashboard").json()["rules"]
    rules.update(automatic=True, auto_below="1200")
    assert (
        client.put(
            "/api/approval-rules", json=rules, headers={"X-Manager-Password": "test"}
        ).status_code
        == 200
    )
    main.ingest(render(sample(-1)))
    first = client.get("/api/dashboard").json()["invoices"][0]
    assert first["status"] == "Needs review"
    assert "Received 0 of 4" in first["issues"][0]
    assert first["posting"] is None


def test_multiple_receipt_lines():
    from documents import Item
    from receiving import Delivery, Order, compare, record

    invoice = sample(-1)
    invoice.items.append(Item(description="Paper", quantity=2, unit_price="10.00"))
    order = Order(po=invoice.po, data=invoice.model_dump(include={"items"}))
    record(order, Delivery(reference="A", quantities=[4, 1]))
    assert compare(order, invoice) == ["Paper · Received 1 of 2 ordered."]
    record(order, Delivery(reference="B", quantities=[0, 1]))
    invoice.items.reverse()
    invoice.items[0].description = " PAPER "
    assert not compare(order, invoice)
    invoice.items[0].description = "Pens"
    assert compare(order, invoice)
    assert compare(Order(data={}), invoice)


def test_upgrade_sample_receipts(client):
    from sqlalchemy.orm import Session

    po = sample(3).po
    with Session(main.engine) as s, s.begin():
        order = s.get(main.Order, po)
        for receipt in order.receipts:
            s.delete(receipt)
        order.data = {k: v for k, v in order.data.items() if k != "items"}
        s.add(main.Order(po="OTHER", data={"po": "OTHER"}))
    for _ in range(2):
        with Session(main.engine) as s, s.begin():
            main.upgrade_samples(s)
    with Session(main.engine) as s:
        assert s.get(main.Order, po).received() == [3]
        assert s.get(main.Order, "OTHER").data == {"po": "OTHER"}
