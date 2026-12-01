# ADR-0005 — Database migration policy

- **Status:** accepted; describes the policy enforced today
- **Date:** 2026-11-24
- **Scope:** SQLite (desktop/development) and PostgreSQL (hosted) schema evolution in `harness/backend`
- **Instrument:** `backend/scripts/init_db.py`, `backend/scripts/schema_parity.py`, `backend/tests/test_schema_equivalence.py`

## Context

The desktop app opens a database that may have been created by any earlier 1.x build, and
the hosted service uses the same model shape on PostgreSQL. A migration cannot be a
one-way rewrite that only works on a freshly created file: doing that would either strand
an existing learner or silently give fresh and upgraded databases different schemas.
`create_all()` creates missing tables but never adds a column to an existing table, which
is exactly the failure mode that made this policy necessary.

## Decision

1. **`SCHEMA_VERSION` is monotonic and explicit.** It lives in `backend/app/db.py`.
   A bump is part of the change that adds the schema objects, not a later cleanup.
2. **Migrations are additive.** New tables are created; new columns are nullable or
   defaulted; no existing row is rewritten or dropped in a migration. An in-place data
   transformation is a separate, idempotent application-level operation with its own
   evidence, never a side effect of `initialize()`.
3. **One initializer for both engines.** `backend/scripts/init_db.py` is the supported
   upgrade path. Any column added to a table that already shipped must also be listed in
   `ADDED_COLUMNS`, or a fresh database gets it and an upgraded one silently does not.
4. **A PostgreSQL reference DDL accompanies every version bump** under
   `backend/migrations/`. The reference and the SQLAlchemy models are compared by
   `scripts/schema_parity.py`; `tests/test_schema_equivalence.py` checks table and column
   parity on both engines. Index drift is a separate check because column parity alone
   cannot see it.
5. **Startup refuses drift.** The backend checks the database version at boot and the
   native launcher checks its own mirrored `expectedSchemaVersion` against
   `backend/app/db.py`. The mirror is allowed only because a drift guard pins it; removing
   the guard makes the duplication a violation of ADR-0006.
6. **Backups precede a version bump in an installed app.** `database_backup.py` owns
   snapshot, manifest and restore semantics; the migration never improvises a copy.

Current version at the time of writing: **schema 13**, whose substrate tables (generated
interactions and evidence, per-learner concept facets/edges and evidence ledger, BKT model
registry and events) were all additive.

## Consequences

- Upgrades are boring and reversible in the sense that no learner row is destroyed. This
  is deliberately bought at the cost of never doing a compacting migration inside
  `init_db.py`.
- Omitting any one of the four bindings — model, initializer, reference DDL, mirrored
  native version — fails a guard rather than producing a bundle that works only on a fresh
  install.
- The native schema constant remains a documented exception, not a precedent. A future
  refactor should make the server the sole source of the value and delete the mirror.

## Enforcement

- `backend/tests/test_schema_equivalence.py`
- `backend/tests/test_database_engines.py`
- `backend/tests/test_backup_resilience.py`
- `native/Tests/LearningHarnessTests/BackendLauncherTests.swift`
  (`testExpectedSchemaVersionMatchesTheBackendSource`)
