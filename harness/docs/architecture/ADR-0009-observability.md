# ADR-0009 — Structured observability without an external dependency

**Status:** accepted, 2026-12-01.
**Context:** a production-readiness audit found that the shipped API could be probed
with `GET /health` and a support report built from the tail of a plain-text log, but
there was no way to answer "which request failed, under which machine-readable code,
and how long did it take". The repo had a central `ApplicationError` catalogue in
`backend/app/core/errors.py`, but nearly every route raised a bare `HTTPException`,
so the catalogue covered almost nothing in practice.

## Decision

1. `backend/app/core/observability.py` owns one stable catalogue,
   `ERROR_CODES`, and `code_for_status()`. Success is `ok`; every error status in
   use has a code. Clients branch on the code, never on prose.
2. Every HTTP response carries `X-Request-Id`. A caller-supplied id is echoed only
   when it matches a conservative character whitelist; otherwise a fresh one is
   minted. The id is bound in a `ContextVar`, so application log records emitted
   during the request carry it too.
3. One JSON object per line goes to `data_dir/observability.jsonl`. The existing
   `backend.log` text tail is untouched, so the learner-facing support report in
   `legal/privacy.md` still names exactly the data it exposes. Secret-shaped values
   are redacted before serialisation.
4. A bounded in-process metric ring and `GET /api/v1/observability` (authenticated)
   expose counts by status and code plus p50/p95/max latency and the 25 most recent
   requests. This is diagnostics, not analytics: it holds no learner content.
5. External export is opt-in and narrow. `HARNESS_OTLP_LOGS_URL` forwards **internal
   errors only** as OTLP/HTTP JSON logs on a daemon thread with a 2 s timeout. A
   collector outage cannot change a learner's response.

## What we did not decide to build

Sentry is not integrated. There is no DSN in this deployment, and an integration that
cannot actually deliver events would be a fake completion. Traces and metrics export
are likewise out of scope: the local JSONL plus the authenticated snapshot are the
authoritative signal until an operator supplies a collector and asks for more.

## Consequences

- Response bodies gain an additive `code` field on FastAPI/Starlette 4xx responses;
  `detail` is unchanged, so existing clients keep working.
- The route surface grows by one (`GET /api/v1/observability`), so
  `tests/fixtures/api_surface.json` and the frozen OpenAPI artifact must be refreshed
  in the same commit.
- `backend/tests/test_observability.py` is the machine guard: it proves the header,
  the correlated log line, redaction, the metrics snapshot, authentication on the new
  route, and that OTLP export fires only for a 500.
