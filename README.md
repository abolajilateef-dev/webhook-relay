# Webhook Relay

A durable webhook relay service: receive inbound webhooks from any provider (GitHub, Stripe, etc.), dedupe them, and forward to configured destinations with retries, exponential backoff, and a persistent delivery log.

## Why

I run several GitHub repos ([ob-engine](https://github.com/abolajilateef-dev/ob-engine), [mdp](https://github.com/abolajilateef-dev/mdp), [lru-cache](https://github.com/abolajilateef-dev/lru-cache)) and want to route webhook events to multiple destinations — Discord for notifications, deploy scripts for CI triggers, structured logs for debugging — without registering a separate endpoint URL with each repo. Hosted options (Hookdeck, Svix) solve this, but I wanted a service I built myself and understand end to end.

## Architecture

```
  External Provider
        |
  POST /ingest/{api_key}
        |
        v
  +----------------+
  | Web (FastAPI)  |  --verify HMAC, filter, dedup (DB unique constraint)-->
  +----------------+
        |
        v
  +----------------+           +------------------+
  |   PostgreSQL   | <-------- |  Redis (arq)     |
  | events,        |           |  job queue       |
  | webhooks       |           +------------------+
  +----------------+                   |
        ^                              v
        |                     +----------------+
        +-------------------- |  Worker (arq)  |
         update delivery log  +----------------+
                                       |
                              POST payload + retries
                                       |
                                       v
                              Destination URL
```

## Features

- **HMAC-SHA256 ingest auth** with constant-time comparison (`hmac.compare_digest`); GitHub-style `sha256=<hex>` signatures.
- **Deduplication at ingest** via a Postgres `UNIQUE(webhook_id, event_id)` constraint — a provider retrying the same delivery writes one row.
- **Orphan recovery**: on dedup hit, if the existing row is `pending` the job is re-enqueued; the worker is idempotent (double-checks `status != 'delivered'` before POSTing).
- **Durable queue** via arq on Redis — jobs survive a process crash. Queue payload is only the event row id; the body stays in Postgres.
- **Retry policy**: 2xx → delivered. 4xx (except 429) → failed, no retry. 429 and 5xx (and network / timeout errors) → exponential backoff (2s, 4s, 8s, 16s, 32s, capped), up to 5 attempts, then failed.
- **Simple filter**: header name/value match plus event-type match. No DSL.
- **Delivery log**: `GET /webhooks/{id}/events?status=&limit=` lists recent events, newest first.
- **Admin bearer token** protects `/webhooks*` endpoints; `/ingest/{api_key}` is public (HMAC is the real auth).

## Delivery guarantee

**At-least-once.** Events are persisted to Postgres before enqueue; the worker holds jobs in Redis until the destination acknowledges with a 2xx. Duplicates at the destination are possible under worker restart — every outbound POST includes an `X-Relay-Event-Id` header so destinations can dedupe.

Provider-side retries (GitHub resends failed deliveries for ~8h, Stripe for ~3d) are deduped at ingest via the Postgres `UNIQUE(webhook_id, event_id)` constraint — no TTL guessing.

## Stack

- **Python 3.12** + FastAPI (web)
- **arq** (Redis-backed background worker)
- **PostgreSQL 16** (events, webhooks, delivery log)
- **Redis 7** (job queue)
- **Docker Compose** (local dev — Postgres + Redis)
- **pytest** + httpx + respx (tests)

Target deploy: **Render** (web + worker), **Neon** (Postgres), **Upstash** (Redis). A `Dockerfile` is included.

## Quickstart (local)

```bash
cp .env.example .env            # edit ADMIN_TOKEN
docker compose up -d            # Postgres + Redis
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head            # run migrations
uvicorn app.main:app --reload   # web, http://localhost:8000
arq app.worker.WorkerSettings   # worker, in another shell
```

Register a webhook, then send a signed event:

```bash
TOKEN=$(grep ADMIN_TOKEN .env | cut -d= -f2)
curl -s -X POST http://localhost:8000/webhooks \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"destination_url":"https://webhook.site/your-id",
       "header_name":"X-Relay-Source","header_value":"github",
       "event_type":"push"}' | tee /tmp/wh.json

API_KEY=$(jq -r .api_key /tmp/wh.json)
SECRET=$(jq -r .secret /tmp/wh.json)
echo '{"zen":"hi"}' | python scripts/fake_github.py \
  --api-key "$API_KEY" --secret "$SECRET" --event-id dlv-$RANDOM
```

## API

| Method | Path                            | Auth           | Purpose                         |
| ------ | ------------------------------- | -------------- | ------------------------------- |
| GET    | `/health`                       | none           | liveness ping                   |
| POST   | `/webhooks`                     | Admin bearer   | create webhook (returns secret) |
| GET    | `/webhooks/{id}`                | Admin bearer   | read webhook (secret redacted)  |
| GET    | `/webhooks/{id}/events`         | Admin bearer   | paginated delivery log          |
| POST   | `/ingest/{api_key}`             | HMAC signature | ingest event                    |

## Test coverage

```
$ pytest -q
...........                                                              [100%]
11 passed in 0.79s
```

Covers: HMAC verify, dedup, orphan re-enqueue, filter miss, unknown api_key, 4xx/5xx/network retry, max-attempt exhaustion, already-delivered skip.

## Status

Built as a code sample for the MLH Fellowship Software Engineering track (Winter 2027 cohort). Build progress is visible in commit history.

- [x] Phase 1 — Scaffolding, README, local infra, DB schema, env config
- [x] Phase 2 — Ingest endpoint: HMAC verification, filter rules, dedup, enqueue
- [x] Phase 3 — Worker: forward with exponential backoff, delivery log, `/webhooks/{id}/events`
- [ ] Phase 4 — Deploy (Render + Neon + Upstash)

## Known limitations

- Single admin bearer token for webhook configuration (not multi-tenant). Correct scope for a personal relay.
- At-least-once delivery, not exactly-once (standard for this class of system — destinations dedupe via `X-Relay-Event-Id`).
- Filter rules are simple header-match + event-type match; no DSL (deliberately out of scope).
- No rate limiting, metrics, or Prometheus/OTel wiring — out of scope.
- `Dockerfile` present; a live deploy on Render + Neon + Upstash is pending.

## License

MIT.
