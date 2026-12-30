import base64
import os
from datetime import UTC, datetime

from google.auth.transport.requests import AuthorizedSession
from google_auth_oauthlib.flow import Flow
from requests import HTTPError

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
CALLBACK = "/api/gmail/callback"


def oauth_flow():
    config = {
        "web": {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    return Flow.from_client_config(
        config,
        scopes=SCOPES,
        redirect_uri=os.getenv(
            "GMAIL_REDIRECT_URI", "http://127.0.0.1:8040" + CALLBACK
        ),
        autogenerate_code_verifier=True,
    )


def parts(payload):
    if payload.get("mimeType", "").lower() == "application/pdf" or payload.get(
        "filename", ""
    ).lower().endswith(".pdf"):
        yield payload
    for child in payload.get("parts", []):
        yield from parts(child)


class Gmail:
    def __init__(self, credentials):
        self.session = AuthorizedSession(credentials)

    def get(self, path, **params):
        response = self.session.get(ROOT + path, params=params, timeout=30)
        response.raise_for_status()
        return response.json()

    def label_id(self, label):
        labels = self.get("/labels")["labels"]
        label_id = next((item["id"] for item in labels if item["name"] == label), None)
        if not label_id:
            raise ValueError("Unknown Gmail label")
        return label_id

    def discover(self, label_id, history_id, enqueue):
        if history_id:
            try:
                return self.changes(label_id, history_id, enqueue)
            except HTTPError as exc:
                if exc.response is None or exc.response.status_code != 404:
                    raise
        checkpoint = self.get("/profile")["historyId"]
        token = None
        while True:
            page = self.get(
                "/messages", labelIds=label_id, maxResults=500, pageToken=token
            )
            enqueue({m["id"] for m in page.get("messages", [])})
            token = page.get("nextPageToken")
            if not token:
                return checkpoint

    def changes(self, label_id, history_id, enqueue):
        token = None
        while True:
            page = self.get(
                "/history",
                startHistoryId=history_id,
                labelId=label_id,
                historyTypes=["messageAdded", "labelAdded"],
                pageToken=token,
            )
            ids = set()
            for change in page.get("history", []):
                for event in change.get("messagesAdded", []):
                    ids.add(event["message"]["id"])
                for event in change.get("labelsAdded", []):
                    if label_id in event["labelIds"]:
                        ids.add(event["message"]["id"])
            enqueue(ids)
            token = page.get("nextPageToken")
            if not token:
                return page["historyId"]

    def message(self, mid, label_id):
        try:
            message = self.get(f"/messages/{mid}", format="full")
        except HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return None
            raise
        labels = message.get("labelIds", [])
        if label_id not in labels or {"TRASH", "SPAM"}.intersection(labels):
            return None
        payload = message["payload"]
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
        return {
            "sender": headers.get("from", ""),
            "subject": headers.get("subject", ""),
            "received": datetime.fromtimestamp(
                int(message["internalDate"]) / 1000, UTC
            ).isoformat(),
            "message_id": mid,
        }, parts(payload)

    def download(self, mid, part):
        body = part["body"]
        if body.get("size", 0) > 8000000:
            return b""
        if "attachmentId" in body:
            body = self.get(f"/messages/{mid}/attachments/{body['attachmentId']}")
        data = body["data"]
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
