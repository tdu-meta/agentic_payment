# Paid Summary Publisher

An API-only service that publishes research summaries and charges agents for the
full content with Tempo's Machine Payments Protocol.

## Endpoints

| Method | Path | Access |
| --- | --- | --- |
| `GET` | `/health` | Free health check |
| `GET` | `/v1/summaries` | Free catalog and prices |
| `GET` | `/v1/summaries/:slug` | MPP charge, then full summary |
| `PUT` | `/v1/summaries/:slug` | Admin bearer token |
| `GET` | `/openapi.json` | Free MPP discovery document |

## Run Locally

```bash
cd services/paid-summary-publisher
npm install
cp .env.example .env
```

Set `MPP_RECIPIENT` to the wallet that should receive payments. Replace both
secrets with random values:

```bash
openssl rand -hex 32
```

Then start the service:

```bash
npm run dev
```

Inspect the free surfaces:

```bash
curl http://localhost:3000/health
curl http://localhost:3000/v1/summaries
curl http://localhost:3000/openapi.json
```

An unpaid request must return `402 Payment Required` without the summary body:

```bash
curl -i http://localhost:3000/v1/summaries/machine-payments-research
```

Purchase it from another terminal with a Tempo wallet:

```bash
tempo request --dry-run \
  http://localhost:3000/v1/summaries/machine-payments-research

tempo request --max-spend 0.02 \
  http://localhost:3000/v1/summaries/machine-payments-research
```

## Publish A Summary

```bash
curl -X PUT http://localhost:3000/v1/summaries/vendor-risk-acme \
  -H "Authorization: Bearer $PUBLISHER_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  --data @- <<'JSON'
{
  "title": "Acme vendor risk",
  "abstract": "A public preview that helps an agent decide whether to buy.",
  "body": "# Acme vendor risk\n\nThe complete paid report...",
  "sources": [
    {"title": "Source title", "url": "https://example.com/source"}
  ]
}
JSON
```

Publishing the same slug updates the artifact and increments its version. The
service writes each JSON file atomically. Mount `PUBLISHER_DATA_DIR` on durable
storage in production.

## Deployment

Build with the included `Dockerfile`. Set `MPP_REALM` to the public hostname,
not an internal container hostname. Keep `MPP_SECRET_KEY` stable across replicas
and store both secrets in the deployment platform's secret manager.

This service does not sponsor client gas. Add a dedicated fee-payer account only
after introducing a strict sponsorship budget and abuse controls.
