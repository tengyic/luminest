# ADR-0007 — Materials connectors, not RAG providers

- **Status:** accepted; no new source is enabled by this decision
- **Date:** 2026-11-30
- **Scope:** course material intake and external knowledge sources
- **Deciders:** architecture governance pass

## Decision

Do **not** add Obsidian, Kiwix, MarginNote 4 or IMA as RAG providers. If any of them is
introduced later, introduce it as a *materials connector*: a read-only adapter that
normalises bytes, text or a URL into the existing `course_builder` intake surface. No
parallel ingestion pipeline, no separate retrieval index, no new claim about mastery.

The single entry point is already implemented:

- `course_builder.intake_text`
- `course_builder.intake_bytes`
- `course_builder.intake_url`
- `course_builder.intake_from`

Every connector must land there. A connector that writes attempts, learning states,
receipts or teaching policy is outside this ADR and is refused.

## Why not four new sources now

The current content problem is depth, not supply. Measured on the graph in use:

| Measure | Value |
|---|---|
| Graph nodes | 2,205 |
| Nodes with a hand-written lesson | 30 |
| Nodes with a four-block generated lesson | 2,041 |
| Nodes with no content at all | 134 |
| `worked_example` blocks | 30 |
| `misconception` blocks | 0 |
| `overlay_concepts` | 0 |

Adding four new sources in this state produces more four-block lessons without worked
examples. That amplifies the failure mode instead of repairing it. The correct sequence is
to fix authored depth and the overlay/authoring audit first, then add material breadth.

## Engineering order if intake is needed

This order is by integration cost and local-first fit, not by user demand.

| Source | Order | Reason |
|---|---|---|
| Obsidian | First | Local Markdown vault; no API or credentials; maps directly to `intake_bytes` |
| Kiwix | Second | Offline archives fit the offline-first requirement, but structure is weak; background reference only, not a course graph source |
| MarginNote 4 | Later | Closed ecosystem; depends on add-on export; macOS-only |
| IMA | Last | Cloud knowledge base plus credentials; conflicts with local-first unless an explicit user consent path exists |

## Consequences

- A future connector is a thin, testable adapter, not a new science or a new source of truth.
- Network unavailability of any connector must leave the ordinary learning flow intact;
  the connector reports a named refusal and the lesson compiler continues from the packs
  and already-intaken material.
- Source licensing is still judged by `ingest/policy.py`. "The vault is local" or "the
  site is open" never upgrades a licence to storable text.
