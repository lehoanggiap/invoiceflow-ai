# InvoiceFlow AI

InvoiceFlow reads supplier invoices and checks them against purchase orders and delivery records. If a supplier bills **$7,560 for four units** and only **three** have arrived, InvoiceFlow blocks approval even when the total matches the order.

## Architecture

![Gmail and uploaded PDFs enter FastAPI. Qwen or OpenAI extracts the data for three-way matching, approval and export.](portfolio/InvoiceFlow-Architecture.png)

## How it works

![Invoice INV-4083 stays on hold until staff record the fourth unit against PO-2381 and a manager can review it.](portfolio/InvoiceFlow.png)

InvoiceFlow skips duplicate PDFs before AI extraction. Configurable rules can approve low-value invoices that pass every check or route exceptions to reviewers by email. Teams can export CSV files or send approved bills to the QuickBooks Online US sandbox.

## Local setup

With Docker Compose and Ollama running locally, run

```sh
ollama pull qwen3-vl:4b-instruct
docker compose up -d --build --wait
```

Open [InvoiceFlow](http://127.0.0.1:8040) → **Purchase orders** → **PO-2381** to record the fourth unit.

[Configuration and integrations](CONFIGURATION.md) · [Optional deployment with Lightsail, Cloudflare Tunnel and GitHub Actions](deploy/README.md)
