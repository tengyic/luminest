# ADR-0008 — MCP is a caller adapter, not a capability bus

- **Status:** accepted
- **Date:** 2026-11-30
- **Scope:** external agent access, MCP, material connectors
- **Instrument:** `backend/app/mcp_server.py`, `backend/tests/test_mcp_server.py`

## Decision

MCP may be used in exactly two shapes.

1. **Luminest as an MCP server (adopted).** An external agent such as WorkBuddy,
   Claude Code or Codex can drive one learning session through an explicit allowlist
   that proxies the public HTTP API. State ownership stays in FastAPI. The bridge does
   not open the database, does not import `toolbox.REGISTRY`, and does not implement a
   second grader.
2. **Read-only material connectors (restricted).** A local stdio connector may read a
   file from a configured root for an admin/teacher bearer token. Non-admin access
   denies by default. Material tools cannot appear on the teaching, attempts or state
   write paths.

Explicitly refused:

- mounting the 51+ internal ToolSpecs as a generic MCP capability surface;
- allowing a remote MCP server to call `/attempts` outside the signed receipt flow;
- allowing any external process to write `learning_states`;
- treating a local vault or "open" website as a licence upgrade.

## Why

The ToolSpecs in `app/harness/toolbox.py` are a protected deterministic capability
surface. They mutate learner state through server-side policy. `user_scope.py` already
lists receipts among the protected tables. Connecting an arbitrary MCP peer to that
surface would move the boundary that makes evidence unforgeable into another process.

DeepTutor's MCP use case — third-party services adding tools to an agent — is a different
product shape. Luminest's tools already have manifest declarations and context gating;
what is missing is not a plugin system but a safe way for another agent to call the
application.

## Offline behaviour

An unavailable MCP peer or material service never blocks an ordinary lesson. The bridge
returns a named refusal to the caller; the app continues from its own packs and already
intaken material (spec §2256). The stdio implementation has no required third-party
package, so installing it cannot break an offline install.

## Enforcement

`backend/tests/test_mcp_server.py` asserts that the MCP tool names are disjoint from
`toolbox.REGISTRY`, that material tools contain no scoring/state paths, that non-admin
material reads are denied, that path traversal is refused, and that a dead backend
produces an error event rather than a crashed process.
