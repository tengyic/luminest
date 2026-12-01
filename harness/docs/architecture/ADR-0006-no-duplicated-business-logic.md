# ADR-0006 — No duplicated business logic

- **Status:** accepted; migration incomplete (see "Known mirrors")
- **Date:** 2026-11-24
- **Scope:** backend, native client, browser client and packaging scripts in `harness/`
- **Instrument:** drift-guard tests named below; no general static analyser

## Context

The product has three surfaces — FastAPI, SwiftUI and a browser workbench — and a
packaging script that probes the running app. When a rule is implemented in more than one
of them, the copies drift: the browser can show a lesson step the server refuses, the app
can enable a button whose route is gone, or a packaging probe can pass while the router
was never collected. Several production defects in this tree were exactly that kind of
drift, not a bug in any single implementation.

## Decision

**A rule has one owner.** Other surfaces may hold a projection of the rule, but never a
second decision procedure.

- The backend owns authentication and account state, mastery and promotion, lesson phase
  and sequence, grading and assistance levels, content validation, SVG sanitisation,
  tenant scoping, and the tool/visual vocabularies. A request that a route would refuse is
  refused on the server even if a client lets it through.
- Native and web clients own presentation and input ergonomics. They may disable a control
  early, cache a projection for responsiveness, and render local feedback, but they must
  treat the server response as authoritative and recover honestly when it differs.
- Packaging probes are a liveness check, not a parallel implementation: they assert that
  a known route exists in the frozen artifact, never what the route should return.

A duplicated literal is acceptable only when a named drift guard fails if the two values
separate. Current examples: the native `expectedSchemaVersion` mirror, token TTL constants
in settings and security, the renderer count in `scripts/package.py`, the route registry
against `FEATURE_ROUTE_PROBES`, and the visual catalog against `VISUAL_TYPES`.

## Prohibited duplications

- A second mastery, BKT or scheduling formula in Swift or JavaScript.
- A second parser for `Authorization`, a second role check, or a second erasure rule.
- A second lesson phase machine or Socratic ladder in the client.
- A second SVG sanitiser or tool-spec validator somewhere other than
  `backend/app/harness/svg_sanitize.py` and the backend validator modules.
- A new client-side "safe default" that contradicts a declared backend refusal.

If a surface needs a answer before the network round trip, it computes a *hint* and
labels it as such; the server answer replaces it.

## Known mirrors

These are deliberate, guarded exceptions, not the model to imitate:

| Mirror | Guard |
| --- | --- |
| Native schema version ↔ `db.SCHEMA_VERSION` | `BackendLauncherTests.swift::testExpectedSchemaVersionMatchesTheBackendSource` |
| Settings TTL ↔ security TTL | `backend/tests/test_security_contract.py` |
| `package.VISUAL_RENDERER_TYPES` ↔ `visual_specs.VISUAL_TYPES` | `backend/tests/test_visual_assets_gate.py` |
| `FEATURE_ROUTERS` ↔ `FEATURE_ROUTE_PROBES` | `backend/tests/test_feature_routers.py` |
| Bundled visual catalog ↔ backend catalog | `backend/tests/test_visual_assets_gate.py` |

The schema mirror remains a known cost of the native launcher boundary; the direction of
travel is to delete it, not to add more mirrors with tests.

## Consequences

- A behaviour change starts in the owning module and is then projected outward. Changing
  only the client is a review rejection unless the change is purely visual.
- A new cross-surface constant must arrive with a guard in the same patch. Without the
  guard it is duplication, regardless of how small the value is.
- The drift guards fail loudly rather than degrading: a stale catalog, route probe or
  schema mirror blocks a release instead of silently showing a broken renderer.
