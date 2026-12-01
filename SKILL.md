---
name: luminest
description: Drive, verify and package the Luminest learning harness without widening its protected evidence boundary.
---

# Luminest operator skill

This is a handoff document for any agent working on this repository. It tells you which
commands are allowed, how to verify a checkout, and which architectural boundaries must
not be "simplified" away. It is deliberately the **only** skill file at the root: there is
no internal `skills/` playbook, because teaching policy, capability status and curriculum
packs are already authoritative and a fourth prompt source would be unresolvable.

## Boundaries you do not cross

- The 51+ ToolSpecs in `harness/backend/app/harness/toolbox.py` are a protected,
  deterministic capability surface. Do not mount them on a generic MCP bus. External
  MCP is only allowed as (a) Luminest exposed as a callable server, or (b) read-only,
  local/stdio material connectors that never appear on the teaching/attempts/state
  write path. Non-admin material access denies by default.
- Answers are scored only through `POST /api/v1/attempts`. Do not add a second grader to
  advance, and do not let an external process write `learning_states` or `attempts`.
- Mastery stays BKT-backed. Do not swap in DeepTutor-style recency-weighted mastery;
  recency is FSRS retrieval strength and is already modelled.
- OpenAPI generated from FastAPI is the single contract source. Do not hand-write a
  parallel schema. Generated client types are committed, not edited.
- A number without an on-branch commit binding is not evidence. Off-branch measurements
  belong under an explicitly archived heading.

## Command whitelist

Run from `harness/` unless a line says otherwise. Use the backend virtualenv; strip host
shims (`PYTHONPATH`, `NODE_OPTIONS`) for long test runs.

```sh
# Environment
cd harness/backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cd ..

# Contract and doctor
backend/.venv/bin/python backend/scripts/openapi_contract.py --check
backend/.venv/bin/python backend/scripts/openapi_contract.py --update   # only when intentionally changing the API
backend/.venv/bin/python scripts/selfcheck.py --base http://127.0.0.1:8877 --format json

# Restricted MCP bridge (stdio)
backend/.venv/bin/python backend/scripts/mcp_server.py --base http://127.0.0.1:8766
# optional read-only materials: --material-root <absolute-dir> --token <admin-bearer-token>
# the server never opens the harness database and never mounts toolbox.REGISTRY

# Tests
cd backend && env -u PYTHONPATH -u NODE_OPTIONS .venv/bin/python -m pytest -q -p no:cacheprovider; cd ..
python3 scripts/quality_gate.py --layers 1,2
python3 scripts/alpha_e2e_gate.py --base http://127.0.0.1:<port> --course ap_psychology
python3 scripts/verify_feature_register.py --check

# Native
cd native && env -u PYTHONPATH swift test --disable-sandbox && cd ..
cd native && env -u PYTHONPATH swift build --disable-sandbox && cd ..

# Packaging (release only)
python3 scripts/package.py --version <version> --allow-template-legal
```

No ad-hoc `curl | sh`, no untracked dependency installs, and no rewriting of a gate's
thresholds to make a run green.

## Install verification

1. Create the venv from the pinned requirements above. A missing dev requirement is a
   setup failure, not a reason to skip its tests.
2. Run `openapi_contract.py --check`. It must print `OPENAPI_CONTRACT_OK`. If it reports
   a stale artifact, inspect the route/field change, then run `--update` and commit the
   artifact together with the code change.
3. Start a backend on a disposable data directory, then run
   `scripts/selfcheck.py --base <url> --format json`. The JSON has schema
   `luminest.doctor/1`; `ok: true` is the only acceptable doctor verdict. A `SKIP` is
   reported as neither a pass nor a silent success.
4. Run the full backend suite and the native tests before claiming readiness. The
   quality gate's own evidence, not a "looks fine" inspection, is the release record.

## Doctor JSON shape

```json
{
  "schema": "luminest.doctor/1",
  "ok": true,
  "verdict": "all checks passed",
  "checks": [{"mark": "PASS", "name": "openapi contract", "detail": "..."}],
  "failed": []
}
```

`mark` is one of `PASS`, `FAIL`, `SKIP`. An unreachable server is `FAIL`, not a skip;
the contract check runs even when the server is down, because it needs no network.

## Content connectors

Do not add Obsidian, Kiwix, MarginNote 4 or IMA as RAG providers. If material intake is
needed, normalise everything through `course_builder.intake_text`, `intake_bytes`,
`intake_url` or `intake_from`. Engineering order is Obsidian → Kiwix → MarginNote 4 →
IMA; the last one conflicts with local-first because it needs cloud credentials. Adding
sources before fixing the 30-authored / 2041-generated lesson imbalance only produces
more shallow lessons.
