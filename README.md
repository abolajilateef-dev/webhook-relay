# Webhook Relay

A durable webhook relay service: receive inbound webhooks from any provider (GitHub, Stripe, etc.), dedupe them, and forward to configured destinations with retries, backoff, and a persistent delivery log.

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

## Delivery guarantee

**At-least-once.** Events are persisted to Postgres before enqueue; the worker holds jobs in Redis until the destination acknowledges with a 2xx. Duplicates at the destination are possible under worker restart — every outbound POST includes an `X-Relay-Event-Id` header so destinations can dedupe.

Provider-side retries (GitHub resends failed deliveries for ~8h, Stripe for ~3d) are deduped at ingest via a Postgres `UNIQUE` constraint on `(webhook_id, event_id)` — no TTL guessing.

## Stack

- **Python 3.12** + FastAPI (web)
- **arq** (Redis-backed background worker)
- **PostgreSQL 16** (events, webhooks, delivery log)
- **Redis 7** (job queue)
- **Docker Compose** (local dev — Postgres + Redis)
- **pytest** + httpx (tests)
- **HMAC-SHA256** signature verification on ingest

Target deploy: **Render** (web + worker), **Neon** (Postgres), **Upstash** (Redis).

## Status

Under active development as a code sample for the MLH Fellowship Software Engineering track (Winter 2027 cohort). Build progress is visible in commit history.

- [x] Phase 1 — Scaffolding, README, local infra (Postgres + Redis via docker-compose), DB schema, env config
- [ ] Phase 2 — Ingest endpoint: HMAC verification, filter rules, dedup, enqueue
- [ ] Phase 3 — Worker: forward with exponential backoff, delivery log, `/events` endpoint
- [ ] Phase 4 — Deploy (Render + Neon + Upstash), connect a real GitHub repo, k6 load test

## Quickstart

*Populated at end of Phase 1.*

## Known limitations

- Single admin bearer token for webhook configuration (not multi-tenant).
- At-least-once delivery, not exactly-once (standard for this class of system — destinations dedupe via `X-Relay-Event-Id`).
- Filter rules are simple header-match + event-type match; no DSL.
- Free-tier deploy has cold starts on the web service; a cron-job.org keepalive pings `/health` every 10 min as mitigation. Documented, not production-hardened.

## License

MIT.