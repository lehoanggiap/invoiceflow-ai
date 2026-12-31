set -eu
schema="ui_test_$$"
db(){ docker compose exec -T db psql -v ON_ERROR_STOP=1 -U invoiceflow -d invoiceflow -c "$1"; }
db "CREATE SCHEMA $schema"
QBO_ENCRYPTION_KEY='' GMAIL_ENCRYPTION_KEY='' INVOICEFLOW_PASSWORD='' DATABASE_URL="postgresql+psycopg://invoiceflow:localdemo@127.0.0.1:55432/invoiceflow?options=-csearch_path%3D$schema" INVOICE_PROVIDER="${TEST_PROVIDER:-labels}" OPENAI_API_KEY='' DEMO=1 .venv/bin/uvicorn main:app --port 8041 &
pid=$!
trap 'kill "$pid" || true; db "DROP SCHEMA $schema CASCADE"' EXIT
for i in {1..30}; do
  if curl -fs http://127.0.0.1:8041/api/dashboard >/dev/null; then break; fi
  sleep .3
done
kill -0 "$pid"
(cd web && TEST_SERVER=http://127.0.0.1:8041 npx playwright test --timeout=180000)
