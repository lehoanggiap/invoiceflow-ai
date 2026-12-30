from datetime import UTC, datetime
from threading import Event, Thread

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from google.auth.exceptions import GoogleAuthError
from requests import RequestException
from sqlalchemy import JSON, Column, Index, Integer, String, func, inspect, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session

SYNC_ERRORS = (
    GoogleAuthError,
    InvalidToken,
    RequestException,
    SQLAlchemyError,
    ValueError,
    KeyError,
    RuntimeError,
    TypeError,
    OSError,
)


class Base(DeclarativeBase):
    pass


class MailJob(Base):
    __tablename__ = "mail_jobs"
    account = Column(String, primary_key=True)
    message_id = Column(String, primary_key=True)
    attempts = Column(Integer, default=0)
    state = Column(String, default="pending")
    completed = Column(JSON, default=list)


queue_index = Index("ix_mail_jobs_account_state", MailJob.account, MailJob.state)


class MailCursor(Base):
    __tablename__ = "mail_cursors"
    account = Column(String, primary_key=True)
    label_id = Column(String, primary_key=True)
    history_id = Column(String, nullable=False)


def init_database(engine):
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
        schema = (conn.get_execution_options().get("schema_translate_map") or {}).get(
            None
        )
        columns = inspect(conn).get_columns("mail_jobs", schema=schema)
        if any(c["name"] == "message" for c in columns):
            table = conn.dialect.identifier_preparer.format_table(MailJob.__table__)
            if schema:
                table = (
                    conn.dialect.identifier_preparer.quote_schema(schema) + "." + table
                )
            conn.execute(
                text(f"ALTER TABLE {table} RENAME COLUMN message TO message_id")
            )
            queue_index.create(conn, checkfirst=True)


class EmailSource(Base):
    __tablename__ = "email_sources"
    bill = Column(Integer, primary_key=True)
    details = Column(JSON, nullable=False)


class Inbox:
    def __init__(self, engine, ingest, account, label, open_client):
        self.open_client = open_client
        self.engine = engine
        self.ingest = ingest
        self.account = account
        self.label = label
        self.wake = Event()
        self.stop = Event()
        self.thread = Thread(target=self.run, daemon=True)
        self.status = {
            "label": label,
            "account": account,
            "running": True,
            "checked": None,
            "error": None,
            "failed": 0,
        }

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join()

    def run(self):
        while not self.stop.is_set():
            self.status.update(running=True)
            try:
                with self.open_client() as client:
                    self.sync(client, self.wake.is_set())
                self.status.update(checked=datetime.now(UTC).isoformat(), error=None)
            except SYNC_ERRORS:
                self.status.update(
                    error="Sync failed. Check Gmail access, label and database."
                )
            finally:
                self.status.update(running=False)
            self.wake.wait(120)

    def sync(self, client, retry=False):
        self.wake.clear()
        label_id = client.label_id(self.label)
        try:
            self.discover(client, label_id)
        finally:
            self.process(client, label_id, retry)

    def discover(self, client, label_id):
        key = (self.account, label_id)
        with Session(self.engine) as s:
            cursor = s.get(MailCursor, key)
            previous = cursor.history_id if cursor else None

        def enqueue(ids):
            if self.stop.is_set():
                raise RuntimeError("Sync stopped")
            if ids:
                with self.engine.begin() as conn:
                    conn.execute(
                        insert(MailJob).on_conflict_do_nothing(),
                        [{"account": self.account, "message_id": mid} for mid in ids],
                    )

        checkpoint = client.discover(label_id, previous, enqueue)
        if previous != checkpoint:
            with Session(self.engine) as s, s.begin():
                s.merge(
                    MailCursor(
                        account=self.account, label_id=label_id, history_id=checkpoint
                    )
                )

    def process(self, client, label_id, retry):
        account = MailJob.account == self.account
        states = ["pending", "failed"] if retry else ["pending"]
        with Session(self.engine) as s:
            failed = (
                0
                if retry
                else s.scalar(
                    select(func.count())
                    .select_from(MailJob)
                    .where(account, MailJob.state == "failed")
                )
            )
            jobs = s.scalars(
                select(MailJob).where(account, MailJob.state.in_(states))
            ).all()
        for job in jobs:
            if self.stop.is_set():
                return
            if job.state == "failed":
                job.attempts = 0
            mid = job.message_id
            completed = job.completed
            errors = False
            try:
                result = client.message(mid, label_id)
                if result is None:
                    with Session(self.engine) as s, s.begin():
                        s.delete(job)
                    continue
                details, attachments = result
                for part in attachments:
                    if self.stop.is_set():
                        return
                    pid = part["partId"]
                    if pid in completed:
                        continue
                    try:
                        raw = client.download(mid, part)
                        self.ingest(
                            raw, dict(details, filename=part.get("filename", ""))
                        )
                    except HTTPException as exc:
                        if exc.status_code != 409:
                            errors = True
                            continue
                    except SYNC_ERRORS:
                        errors = True
                        continue
                    completed = [*completed, pid]
            except SYNC_ERRORS:
                errors = True
            with Session(self.engine) as s, s.begin():
                s.add(job)
                job.completed = completed
                job.attempts += 1
                job.state = (
                    ("failed" if job.attempts >= 3 else "pending") if errors else "done"
                )
                failed += int(errors)
        self.status.update(failed=failed)
