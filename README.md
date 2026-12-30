# InvoiceFlow AI

InvoiceFlow AI helps accounts payable teams spend less time retyping invoices and catch discrepancies before approval. It extracts data from PDFs, flags duplicates and compares each invoice with its purchase order. Reviewers can check the original document alongside the extracted fields and see exactly what needs attention.

For example, a supplier invoices $2,520 against a $2,420 purchase order. InvoiceFlow flags the $100 difference and blocks approval until the reviewer resolves it.

## Architecture

![InvoiceFlow AI architecture showing six steps from PDF upload to CSV export, with Qwen, OpenAI and PostgreSQL](portfolio/InvoiceFlow-Architecture.png)

The **React** dashboard connects to a **FastAPI** backend. The diagram shows a hosted Qwen integration via OpenRouter. The current app uses **Qwen via Ollama** or **OpenAI** for extraction. Python applies the approval rules independently of the AI model, and **PostgreSQL** stores the PDFs, purchase orders, invoice revisions and approval history.

## How it works

![InvoiceFlow architecture from PDF upload through AI extraction, purchase order checks and human approval](portfolio/InvoiceFlow.png)

1. **Upload a PDF.** InvoiceFlow rejects identical files before calling the AI model.
2. **Extract and validate.** The model reads supplier details, dates, line items and totals. The backend checks for duplicate invoice numbers from the same supplier, verifies the arithmetic and matches the supplier, currency and total to the purchase order.
3. **Review and approve.** Reviewers correct errors against the original PDF. Approval locks the record and prevents reuse of the purchase order.
4. **Export to CSV.** Filter invoices by status or search by supplier, invoice number or purchase order, then export the matching records.

## Setup

Use Docker Compose, Python 3.12+ with uv, Node.js 24 and Ollama. Start Ollama first, then run the following commands from the project directory.

```sh
ollama pull qwen3-vl:4b-instruct
docker compose up -d --wait
uv sync --locked
(cd web && npm ci && npm run build)
uv run uvicorn main:app --port 8040
```

Open [InvoiceFlow](http://127.0.0.1:8040) and select **Upload invoice** to download a sample PDF. To use OpenAI instead, skip the Ollama steps and set `INVOICE_PROVIDER=openai` and `OPENAI_API_KEY` before starting FastAPI.

**The app has no built-in authentication.** Keep it on localhost and use sample documents until access controls are in place.
