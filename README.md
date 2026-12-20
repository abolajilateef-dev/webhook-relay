# Webhook Relay

A durable webhook relay service: receive inbound webhooks from any provider (GitHub, Stripe, etc.), deduplicate them, and forward to configured destinations with exponential-backoff retries and a persistent delivery log.

## Why

I actively work on a few GitHub repos ([ob-engine](https://github.com/abolajilateef-dev/ob-engine), [mdp](https://github.com/abolajilateef-dev/mdp), [lru-cache](https://github.com/abolajilateef-dev/lru-cache)) and kept wanting `push` events in multiple places at once — a Discord channel for visibility, a separate log to grep, and eventually CI deploy hooks. GitHub's webhook config is one URL per event type per repo, so I'd either paste the same URL in several places or hand-wire a tiny forwarder per project.

Hookdeck and Svix exist and probably do this better than anything I'll build. I wanted to build it anyway — a webhook relay is a compact exercise in the three things real backend systems quietly struggle with: HMAC verification, idempotent dedup across provider retries, and at-least-once delivery with sensible retry semantics. Building it was the only way I was going to actually understand what the hosted options do.

## Architecture

```
  External Provider
         |
   POST /ingest/{api_key}
         v
  +--------------------+            +---------------+
  |   Web (FastAPI)    |  insert -> |  PostgreSQL   |
  |  HMAC · filter     |            |  webhooks,    |
  |  insert · enqueue  |            |  events       |
  +--------------------+            +---------------+
            |                              ^
            | enqueue(event_row_id)        | read event + webhook
            v                              | update status/attempts
  +------------------+          +---------------------+
  |  Redis (arq)     | ------>  |  Worker (arq)       |
  |  job queue       |   pop    |  POST + retries     |
  +------------------+          +---------------------+
                                         |
                                         v
                                  Destination URL
                                  (+ X-Relay-Event-Id)
```

## Features

- **HMAC-SHA256 ingest auth** with constant-time comparison (`hmac.compare_digest`); accepts GitHub-style `sha256=<hex>` signatures.
- **Deduplication at ingest** via a Postgres `UNIQUE(webhook_id, event_id)` constraint — a provider retrying the same delivery writes one row, not many.
- **Orphan recovery:** on a dedup hit where the existing row is still `pending`, the forward job is re-enqueued. The worker is idempotent — it double-checks `status != 'delivered'` before every POST.
- **Durable queue** via `arq` on Redis — jobs survive process crashes. The queue stores only the event row id; the payload bytes stay in Postgres, which is the source of truth.
- **Retry policy:** `2xx` → delivered. `4xx` (except `429`) → failed, no retry. `429` and `5xx` (and timeouts / network errors) → exponential backoff (2s, 4s, 8s, 16s, 32s, capped), up to 5 attempts, then failed.
- **Simple filter:** header name/value match plus event-type match. No DSL, deliberately.
- **Delivery log** via `GET /webhooks/{id}/events?status=&limit=`, newest first. All timestamps are UTC.
- **Admin bearer token** protects every `/webhooks*` endpoint. `/ingest/{api_key}` is the only public route — the HMAC signature is the real authentication there.

## Delivery guarantee

**At-least-once.** Events are persisted to Postgres before enqueue; the worker holds jobs in Redis until the destination acknowledges with a `2xx`. Duplicates at the destination are possible under worker restart — every outbound POST includes an `X-Relay-Event-Id` header so destinations can dedupe.

Provider-side retries (GitHub resends failed deliveries for ~8h, Stripe for ~3d) are deduped at ingest via the Postgres `UNIQUE(webhook_id, event_id)` constraint — no TTL guessing, no Redis cache sizing.

## Stack

- **Python 3.12** + FastAPI
- **arq** (Redis-backed background worker)
- **PostgreSQL 16** (events, webhooks, delivery log)
- **Redis 7** (job queue)
- **Docker Compose** for local Postgres + Redis
- **pytest** + `httpx` + `respx` for the test suite
- **Alembic** for schema migrations

A `Dockerfile` and `render.yaml` are included for a Render + Neon + Upstash deploy (see Status).

## Quickstart (local)

```bash
cp .env.example .env            # edit ADMIN_TOKEN
docker compose up -d            # Postgres + Redis
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head            # run migrations
pytest -q                       # verify the test suite
uvicorn app.main:app --reload   # web, http://localhost:8000
arq app.worker.WorkerSettings   # worker, in another shell
```

Register a webhook, then send a signed event:

```bash
TOKEN=$(grep ADMIN_TOKEN .env | cut -d= -f2)

curl -s -X POST http://localhost:8000/webhooks \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"destination_url":"https://webhook.site/your-id",
       "header_name":"X-Relay-Source","header_value":"github",
       "event_type":"push"}' | tee /tmp/wh.json

API_KEY=$(jq -r .api_key /tmp/wh.json)
SECRET=$(jq -r .secret /tmp/wh.json)

echo '{"zen":"hi"}' | python scripts/fake_github.py \
  --api-key "$API_KEY" --secret "$SECRET" --event-id dlv-$RANDOM
```

The destination URL at `webhook.site` should receive the forwarded request within a few seconds, with `X-Relay-Event-Id` set to `dlv-...`.

## Demo

![Forwarded event in webhook.site](docs/demo.png)

A signed fake GitHub `push` event is sent to `/ingest/{api_key}` locally. The relay 
verifies HMAC, dedupes against `UNIQUE(webhook_id, event_id)`, enqueues the forward, 
and the worker POSTs the raw payload to webhook.site with `X-Relay-Event-Id` set — 
visible above as `dlv-22382`.

## API

| Method | Path                      | Auth           | Purpose                                  |
| ------ | ------------------------- | -------------- | ---------------------------------------- |
| GET    | `/health`                 | none           | liveness ping                            |
| POST   | `/webhooks`               | admin bearer   | create webhook (returns `api_key`+`secret`) |
| GET    | `/webhooks/{id}`          | admin bearer   | read webhook (secret redacted)           |
| GET    | `/webhooks/{id}/events`   | admin bearer   | paginated delivery log                   |
| POST   | `/ingest/{api_key}`       | HMAC signature | ingest event                             |

The `secret` is returned **once** on `POST /webhooks` and never again — paste it into the provider's webhook config (GitHub's "Secret" field, Stripe's signing secret, etc.) immediately.

## Test coverage

```
$ pytest -q
...........                                                              [100%]
11 passed in 0.79s
```

Covers HMAC verification (valid, invalid, missing), ingest dedup, orphan re-enqueue, filter miss, unknown `api_key`, and the worker's retry behavior across `4xx`, `5xx`, timeouts, and network errors — plus max-attempt exhaustion and the already-delivered skip path.

## Status

Built as a code sample for the MLH Fellowship Software Engineering track (Winter 2027 cohort). Build progress is visible in the commit history.

- [x] Phase 1 — Scaffolding, local infra, DB schema, env config
- [x] Phase 2 — Ingest endpoint: HMAC verification, filter, dedup, enqueue
- [x] Phase 3 — Worker: forward with exponential backoff, delivery log, `/webhooks/{id}/events`

Deployment is deferred. `Dockerfile` and `render.yaml` describe the target topology (Render web + Render worker + Neon Postgres + Upstash Redis), but the free-tier configuration requires compressing web + worker into a single Python process. That consolidation lives in a follow-up branch; the architecture in this repo remains the two-process design that production would use.

## Known limitations

- Single admin bearer token for webhook configuration — not multi-tenant. Correct scope for a personal relay.
- At-least-once delivery, not exactly-once. Downstream services dedupe via the `X-Relay-Event-Id` header on every outbound POST.
- Filter rules are intentionally simple: header-name/value match plus event-type match. No DSL.
- No rate limiting, Prometheus metrics, or OpenTelemetry wiring — out of scope for this pass.
- Not currently hosted publicly; `docker compose up` is the only demo path right now.

## License

MIT.