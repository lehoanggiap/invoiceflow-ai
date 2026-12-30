from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import main
from documents import render, sample
from providers import extract


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("INVOICE_PROVIDER", "labels")
    monkeypatch.setenv("DEMO", "1")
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
        assert "total" in payload["format"]["properties"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": d.model_dump_json()}},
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
    parse.return_value.output_parsed = d
    assert extract(render(d)) == (d, "OpenAI")
    assert parse.call_args.kwargs["store"] is False
