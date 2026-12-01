# ADR-0010 — Report thin courses; do not synthesise teaching depth

**Status:** accepted, 2026-12-01.

## Context

The 2026-12 production-readiness audit gave a reproducible-sounding number: 2,041
generated lessons with no worked example and no misconception block. The current tree
confirms the shape of it — `scripts/curriculum_depth.py --check` derives **2,079
concepts across 21 courses, 2,041 generated, 38 with a worked example, 0 with a
misconception block, 1.83% review coverage** from the same `course_concepts()` data the
   API serves; the same report counts **2,205 combined graph nodes, 141 without a
   lesson** in any course.

A generated concept with two concept blocks and four questions is a real course node.
It is not reviewed teaching depth. The tempting fix is to ask a model to emit a worked
example and a misconception for every node and count them as covered. That would turn
an honest structural lesson into an unverified teaching claim, which spec §3.4 forbids.

## Decision

1. Teaching depth is reported, never inferred from the presence of a lesson.
   `backend/scripts/curriculum_depth.py` is the only authority for the counts and
   separates `reviewed`, `model_drafted` and `without_depth`.
2. The report is machine-checkable (`--check`) and its internal consistency is guarded
   by `backend/tests/test_curriculum_depth.py`. The check rejects inflated review
   claims; it deliberately does **not** fail merely because generated courses are thin.
3. No bulk synthesis of worked examples or misconceptions is performed in this change.
   Adding depth means a content project: authoring against a real source, mechanical
   answer checks, and human review before a concept is counted as `reviewed`.
4. No learning-effectiveness gain is claimed from any of these counts. There are no
   external learners, no sample size and no confidence interval.

## Consequences

- The README states the shortfall as a measured limit, not as a success metric.
- A reviewer can reproduce every number with one command and see the shortfall in the
  JSON report's `status` and `generated_without_depth` fields.
- Closing the gap requires budgeted content work and a real study. It cannot be closed
  by a prompt or by relabelling generated prose as reviewed.
