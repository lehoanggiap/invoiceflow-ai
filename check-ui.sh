set -eu
schema="ui_test_$$"
port=$(.venv/bin/python -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
db(){ docker compose exec -T db psql -v ON_ERROR_STOP=1 -U invoiceflow -d invoiceflow -c "$1"; }
db "CREATE SCHEMA $schema"
NOTIFICATION_MODE=preview SMTP_FROM='sender@example.test' ACCOUNTING_EMAIL='review@example.test' MANAGER_EMAIL='manager@example.test' INVOICEFLOW_URL=http://127.0.0.1:$port QBO_ENCRYPTION_KEY='' GMAIL_ENCRYPTION_KEY='' INVOICEFLOW_PASSWORD='' INVOICEFLOW_MANAGER_PASSWORD='ui-test-manager' DATABASE_URL="postgresql+psycopg://invoiceflow:localdemo@127.0.0.1:55432/invoiceflow?options=-csearch_path%3D$schema" INVOICE_PROVIDER="${TEST_PROVIDER:-labels}" OPENAI_API_KEY='' DEMO=1 .venv/bin/uvicorn main:app --port $port &
pid=$!
trap 'kill "$pid" || true; db "DROP SCHEMA $schema CASCADE"' EXIT
for i in {1..30}; do
  kill -0 "$pid"
  if curl -fs http://127.0.0.1:$port/api/dashboard >/dev/null; then break; fi
  sleep .3
done
kill -0 "$pid"
(cd web && TEST_SERVER=http://127.0.0.1:$port npx playwright test --timeout=180000)
