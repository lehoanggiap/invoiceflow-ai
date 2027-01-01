# InvoiceFlow configuration

## Local setup

With Docker Compose 2.24+ and Ollama running on Docker Desktop's host, run

```sh
ollama pull qwen3-vl:4b-instruct
docker compose up -d --build --wait
```

Open [InvoiceFlow](http://127.0.0.1:8040) → **Upload invoice** for a sample PDF. The app and PostgreSQL bind to localhost. For backend development, start only Postgres with `docker compose up -d --wait db`.

Set optional settings in a private `.env` and rerun Compose. Use `OLLAMA_URL` for a different Ollama host, `INVOICE_PROVIDER=labels` for basic text parsing without AI, or `INVOICE_PROVIDER=openai` with `OPENAI_API_KEY`.

## Single-server setup

Set distinct `POSTGRES_PASSWORD`, `INVOICEFLOW_PASSWORD` and `INVOICEFLOW_MANAGER_PASSWORD` values in the server's `.env`. Select an extraction provider as above.

```sh
docker compose -f compose.yaml -f compose.production.yaml up -d --build --wait
```

This starts a separate database with no published port, skips sample data and restarts services automatically. The app listens on localhost port 8040. Sign in as `invoiceflow`.

[Lightsail, Cloudflare Tunnel and GitHub Actions setup](deploy/README.md) is optional. Deployment is disabled by default.

## Approval rules

Set a separate `INVOICEFLOW_MANAGER_PASSWORD` before startup to edit **Approval rules** or approve as a manager. By default, managers must approve amounts above $5,000 and all non-USD invoices. Auto-approval is off. When enabled, it applies only to new USD imports below $500 that pass every check. Both limits are editable.

## Email notifications (optional)

Notifications are off by default. Set `NOTIFICATION_MODE=preview` before startup, upload an invoice and expand **Email preview**. Accounting gets discrepancies and standard approvals. Managers get invoices requiring their approval. Each email links to the invoice without attaching the PDF.

For delivery, set `NOTIFICATION_MODE=smtp`, `SMTP_HOST`, `SMTP_FROM`, `ACCOUNTING_EMAIL`, `MANAGER_EMAIL` and `INVOICEFLOW_URL` in your private `.env`. Use `SMTP_USER` and `SMTP_PASSWORD` for authentication. The worker requires STARTTLS and defaults to port 587 (`SMTP_PORT`). After three failed attempts, open the invoice and select **Retry email**.

## Gmail (optional)

1. Enable the Gmail API and create a [Web application OAuth client](https://developers.google.com/identity/protocols/oauth2/web-server). Register `http://127.0.0.1:8040/api/gmail/callback` as the redirect URI.
2. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `INVOICEFLOW_PASSWORD` and `GMAIL_ENCRYPTION_KEY` in a private `.env`. Generate the key once with `uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`.
3. Rerun Compose. Sign in as `invoiceflow` and click **Connect Gmail**.

Google grants mailbox-wide read access. InvoiceFlow checks all PDFs under the `Invoices` label (override with `GMAIL_LABEL`). OpenAI receives those files if selected. **Disconnect** deletes encrypted tokens and keeps imported invoices.

## QuickBooks Online (US sandbox only)

1. Create an [Intuit sandbox](https://developer.intuit.com/app/developer/qbo/docs/develop/sandboxes/manage-your-sandboxes) and register `http://localhost:8040/api/quickbooks/callback` under Development. Use sample data.
2. In `.env`, set `QBO_CLIENT_ID`, `QBO_CLIENT_SECRET`, `INVOICEFLOW_PASSWORD`, a separate Fernet key as `QBO_ENCRYPTION_KEY` and `QBO_EXPENSE_ACCOUNT_ID` (an active Expense account’s internal ID).
3. Rerun Compose. Open [localhost](http://localhost:8040), sign in as `invoiceflow` and select **Connect QuickBooks**.

For the sample PDF, create a sandbox vendor named **Meridian Office**. Approving INV-4087 creates a $1,050 bill, including $50 tax as a separate expense line. Only new approvals sync. Open an approved invoice to retry a failed posting or view its bill.
