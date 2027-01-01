# InvoiceFlow AI

InvoiceFlow AI reduces manual entry for accounts payable teams and catches discrepancies before approval. When a supplier bills $2,520 against a $2,420 purchase order, InvoiceFlow flags the **$100 difference** and blocks approval until a reviewer resolves it.

## Architecture

![InvoiceFlow architecture from PDF upload to CSV export](portfolio/InvoiceFlow-Architecture.png)

React connects to FastAPI. Python enforces approval rules, and PostgreSQL stores documents and audit history. Extraction uses local Qwen via Ollama or OpenAI. OpenRouter appears in the diagram as a design option.

## How it works

![Invoice review and approval workflow](portfolio/InvoiceFlow.png)

1. Upload PDFs or let InvoiceFlow check a Gmail label every two minutes. Identical files skip AI extraction.
2. AI classifies each PDF and extracts invoice details. Python checks for duplicates and calculation errors, then matches invoice lines against the purchase order and recorded deliveries.
3. Record partial deliveries under **Purchase orders**. If a supplier invoices four units and only three arrived, approval stays blocked until the fourth arrives. Each order supports one approved invoice.
4. Export filtered invoices to CSV or automatically create bills in a connected QuickBooks sandbox on approval.

## Local setup

Requires Docker Compose, Python 3.12+ with uv, Node.js 24 and a running Ollama instance.

```sh
ollama pull qwen3-vl:4b-instruct
docker compose up -d --wait
uv sync --locked
(cd web && npm ci && npm run build)
uv run uvicorn main:app --port 8040
```

Open [InvoiceFlow](http://127.0.0.1:8040) → **Upload invoice** for a sample PDF. Keep the app on localhost. Password protection is off by default.

For OpenAI, skip Ollama and set `INVOICE_PROVIDER=openai` and `OPENAI_API_KEY` before startup.

### Approval rules

Set a separate `INVOICEFLOW_MANAGER_PASSWORD` before startup to edit **Approval rules** or approve as a manager. By default, managers must approve amounts above $5,000 and all non-USD invoices. Auto-approval is off. When enabled, it applies only to new USD imports below $500 that pass every check. Both limits are editable.

### Email notifications (optional)

Notifications are off by default. Set `NOTIFICATION_MODE=preview` before startup, upload an invoice and expand **Email preview**. Accounting gets discrepancies and standard approvals. Managers get invoices requiring their approval. Each email links to the invoice without attaching the PDF.

For delivery, set `NOTIFICATION_MODE=smtp`, `SMTP_HOST`, `SMTP_FROM`, `ACCOUNTING_EMAIL`, `MANAGER_EMAIL` and `INVOICEFLOW_URL` in your private `.env`. Use `SMTP_USER` and `SMTP_PASSWORD` for authentication. The worker requires STARTTLS and defaults to port 587 (`SMTP_PORT`). Start with `uv run --env-file .env uvicorn main:app --port 8040`. After three failed attempts, open the invoice and select **Retry email**.

### Gmail (optional)

1. Enable the Gmail API and create a [Web application OAuth client](https://developers.google.com/identity/protocols/oauth2/web-server). Register `http://127.0.0.1:8040/api/gmail/callback` as the redirect URI.
2. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `INVOICEFLOW_PASSWORD` and `GMAIL_ENCRYPTION_KEY` in a private `.env`. Generate the key once with `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`.
3. Start one server with `uv run --env-file .env uvicorn main:app --port 8040`. Sign in as `invoiceflow` and click **Connect Gmail**.

Google grants mailbox-wide read access. InvoiceFlow checks all PDFs under the `Invoices` label (override with `GMAIL_LABEL`). OpenAI receives those files if selected. **Disconnect** deletes encrypted tokens and keeps imported invoices.

### QuickBooks Online (US sandbox only)

1. Create an [Intuit sandbox](https://developer.intuit.com/app/developer/qbo/docs/develop/sandboxes/manage-your-sandboxes) and register `http://localhost:8040/api/quickbooks/callback` under Development. Use sample data.
2. In `.env`, set `QBO_CLIENT_ID`, `QBO_CLIENT_SECRET`, `INVOICEFLOW_PASSWORD`, a separate Fernet key as `QBO_ENCRYPTION_KEY` and `QBO_EXPENSE_ACCOUNT_ID` (an active Expense account’s internal ID).
3. Run `uv run --env-file .env uvicorn main:app --port 8040`. Open [localhost](http://localhost:8040), sign in as `invoiceflow` and select **Connect QuickBooks**.

For the sample PDF, create a sandbox vendor named **Meridian Office**. Approving INV-4087 creates a $1,050 bill, including $50 tax as a separate expense line. Only new approvals sync. Open an approved invoice to retry a failed posting or view its bill.
