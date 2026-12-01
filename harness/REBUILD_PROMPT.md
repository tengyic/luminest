# Luminfest — end-to-end repair and content-autonomy brief

You are working on Luminfest: a native macOS learning harness (SwiftUI client, FastAPI
backend, 102 endpoints, 51 agent tools, 37 tables, 1518 tests). Every subsystem is
implemented and the test suite passes. **It still does not teach anyone.** Your job is to
make a stranger able to sit down, name a topic, and be taught — then to remove the
developer-authored content that currently props the demo up.

Read this whole brief before touching anything. It is designed so you do not have to
explore the repository to understand it.

---

## 1. How to read the code without burning your context

Do **not** read the source tree to orient yourself. It is ~1.63M tokens and you do not need
it.

- `harness/context/00-use-this.md` — how to use the pack, invariants, environment traps
- `harness/context/01-repo-map.md` — all 180 files: LOC, purpose, public symbols
- `harness/context/02-interfaces.md` — 101 endpoints, 51 tools, 37 tables, capability ids
- `harness/context/03-tests.md` — 1518 test names, i.e. the behavioural spec
- `harness/context/04-open-gaps.md` — the audit against the product brief

Together ~38k tokens. If the pack looks stale, regenerate it:
`cd harness && python3 scripts/context_pack.py`

**Before editing any file**, get its blast radius:

```
python3 scripts/context_pack.py --near backend/app/<file>.py
```

That prints its importers and the tests that touch it. Use it instead of reading
neighbouring modules speculatively.

Rules: never open a file to learn what it is for — the map says. Fetch spans, not modules.
Trust the test names; do not re-derive behaviour they already state.

---

## 2. The reported failure

A user logged in with a normal account. The course did not start. They typed questions and
got no response.

---

## 3. Root cause — FIXED 2026-11-08, do not re-derive

**Historical defect (verified 2026-11-04, reproduced below).** A learner's response was
never captured. `check_understanding` served a question and recorded nothing;
`AdvanceInput` carried only `order`/`outcome`/`seconds`/`note`, so the client advanced a
block with `outcome: "done"` without the choice. No endpoint accepted an answer. The
consequence was: no attempt row, `learning_states` stuck at `PRIOR` 0.15, no diagnosis,
and FSRS / IRT / KST / adaptation starved of input — the lesson degraded to a slideshow.

**Current state — repaired in `cbe84d3` ("Repair the learning evidence loop").** The
answer channel now has exactly one scoring path:

- `check_understanding` (`backend/app/harness/toolbox.py`, currently near line 913) issues
  a signed question receipt through `app/receipts.py` and explicitly directs the caller to
  `POST /api/v1/attempts`. It writes no attempt itself — issuing a question is not evidence.
- `GET /api/v1/procedure/runs/{run_id}/next-item` issues the same receipt shape for a
  block's bound question. `AdvanceInput` deliberately still has **no answer field**: the
  answer goes to `/attempts`, so a lesson answer and a practice answer are graded by one
  implementation and write one kind of `attempt` row. A second grader in the advance route
  would eventually disagree with the first.
- `POST .../advance` returns **409** while a commitment block's bound questions have no
  recorded attempt. `skipped` stays an honest, available outcome.
- Native `LessonProcedure.swift` and the web `Quiz.tsx` both POST `question_id` + signed
  `receipt` to `/attempts`. Attempt rows move `learning_states`; diagnosis, FSRS scheduling
  and replanning have real input again.

**Evidence, not assertion.** `harness/docs/evidence/2026-11-08-first-person.md` records a
29/29 run on a fresh DB with a brand-new learner, an unseen topic and no seeded content:
step 09a shows `done` refused with `attempts: 0 → 0`, step 09b the signed question, step 09c
graded answers, step 09d `done` accepted, step 12 `learning_states` moved with an FSRS
state, and step 13 a recompiled plan. Re-run on 2026-11-30 against schema 13: the same
answer-channel steps all pass (28/29 overall; the one failure is an absent external
VoiceStudio backend at `127.0.0.1:3900`, i.e. a declared dependency, not a scoring defect).

**Second, independent cause of thin content — still open.** `_require_teacher`
(`backend/app/harness/toolbox.py`) refuses every asset-creation tool for a learner role,
and `_ensure_operator` promotes only the oldest account. A freshly registered user is a
learner, so the harness *declines to generate* and the UI can look content-starved. Confirm
this before concluding the content is missing.

Do not rebuild the answer channel; it is wired end to end. The remaining work is the
content-authoring gate and the items in §6.

---

## 4. Definition of done — an observable run, not a test count

The suite passing is not evidence. Produce a scripted first-person run and attach its
output. It must use a fresh database and a brand-new account, with no seeded courses and no
operator promotion:

1. Start the backend on a fresh DB. Register (needs `age_confirmed` **and** `accept_terms`,
   else 422).
2. Ask for a course on a topic **not in `curriculum.py`** — pick something the repo has
   never seen.
3. Confirm: a syllabus is produced; a procedure run starts; the first block renders; a deck
   is materialised; the tutor speaks.
4. Answer a question. Confirm an attempt row exists and `learning_states` moved.
5. Confirm the diagnosis is specific (concept / calculation / procedure), not generic.
6. Confirm the next block changed because of that answer.
7. Repeat until the lesson ends. Confirm a summary and the next scheduled review.

Each step needs a pass criterion you can observe (status code, row count, rendered text).
A step that "seems fine" is a fail.

---

## 5. Content autonomy — the real bar

The complaint is that a lot of the current material was authored by the developers, not
generated by the harness. Every artifact below must be produced **at request time, from a
topic the learner names**, and must be good enough that a teacher would use it.

| Artifact | Existing tool | Bar |
|---|---|---|
| Multimodal images | `image_generate`, `find_image`, `image_search` | Relevant, correctly captioned, licence-clear, embedded in the lesson |
| Video | `find_video`, `search_videos` | Verified embeddable; a video that cannot be verified is a link, never an assumption |
| Slides | `generate_slides`, `build_presentation`, `deck_control` | Real typography and layout — headings, hierarchy, readable type. Not bullet soup |
| Flashcards | `compose_content(kind='cards')` | Grounded in the actual source, scheduled by FSRS-6 |
| Simulations | `write_simulation`, `edit_simulation`, `check_simulation` | Validated **and** checked at runtime; a non-finite number in visible text is a failure |
| Speech | `text_to_speech` (local VoiceStudio) | Fluent; interruption-aware; degrades to text with a stated reason |
| Whiteboard | `whiteboard_*`, `board_*`, `illustrate_course` | Draw, place images, label with text boxes, rotate/scale — while speaking |
| Course design | `author_course`, `draft_course`, `extend_course` | NotebookLM-like: take the learner's goal, search real sources, design a syllabus, then generate |

**Hard rule: no dev-authored shortcut.** If a course can only be taught because
`curriculum.py` holds hand-written lessons for ~30 of 164 graph nodes, that is the defect,
not the safety net. Generated content must be at least as good as what is there now.

**Absence is designed.** A missing provider degrades to a declared fallback with a reason.
It never raises, and it never fakes output. Do not "fix" a missing capability by inventing
a plausible artifact.

---

## 6. Gaps from the product brief — status 2026-11-08

Details and file pointers in `context/04-open-gaps.md`. Evidence:
`docs/evidence/2026-11-08-first-person.md`.

1. **Unit projects — partial.** Written submission, reflection, AI disclosure, the unit
   rubric, formative feedback and per-account drafts exist (`Project`, `ProjectDrafts.swift`,
   `ProjectsView`). An observation can be attached to the real artifact. **Still missing:**
   camera capture / on-camera presentation recording, and a teacher-scored certified grade.
   The feedback text says plainly that it is a formative rubric checklist, not a correctness
   claim.
2. **Multi-perspective analytics — implemented, with declared limits.** All five named
   dimensions now have a scoring path in `app/perspectives.py` and a native surface. A
   dimension is populated **only** by a written rubric observation attached to an artifact
   that exists; an unobserved dimension is `value: null`, never a percentage inferred from
   foreground activity. Cognitive attention stays explicitly `not_measured`. Collaboration
   requires a teacher-recorded group observation (`group_size >= 2`); there is still no
   direct peer-to-peer collaboration surface. These are human judgements, not validated
   psychometric instruments.
3. **Formally graded unit tests — partial.** `app/assessment_book.py` declares one standard
   per unit topic, scores it from server-graded `Attempt` rows, and refuses a unit grade
   until **every** declared standard has at least two attempts; a frozen `unit_grades` row
   keeps the standards as they were at grading time. **Still missing:** alignment to
   external academic standards (Common Core / AP). The API states that the score is a
   formative, course-local mastery measure — not an accredited, proctored or AP grade.
4. **Teacher clone — still transcript-only.** The brief wanted video CV, facial expression,
   body language and voice tone. It was called a bonus; still do it last or not at all.
5. **Live training — deliberately not built.** `training.py` is a consent ledger plus an
   offline worker export. IRT/KST are fitted, not gradient-trained; "training while the
   user is using it" is a different product decision, not a missing function.

---

## 7. Invariants — violating these still runs, and quietly harms learners

- **Decision layers never collapse**: `teaching/policy` (what to teach) · `session`
  (phase/turn) · `procedure` (activities) · `supervision` (should we interrupt) ·
  `classroom` (state machine). `classroom` imports supervision's primitives.
- **`mastery_known` is not `mastery`.** `PRIOR` 0.15 means "no attempts yet"; only the
  route sets the flag.
- **Never punish.** Away is not guilt. Suspicion (too fast, original-not-variant, cannot say
  why) routes to a variant question or an explain-back — never to a detector or a ban.
- **A plan is a promise.** Store the compiled plan; only *existing* artifacts may be
  promised, and a missing one becomes `skipped`. A plan that reshapes mid-session is not a
  lesson.
- **Evidence over vibes.** Every adaptation must cite what it adapted on. The entertain-vs-
  progress tradeoff is real: engagement that does not move mastery is a failure, not a win.

---

## 8. Environment traps that will waste your time

- `grep "a\|b"` silently matches nothing here (toybox grep, no BRE alternation). Use
  `grep -E`. An empty result is not evidence until the query is proven to work.
- Tests need cwd `backend/` and a `TMPDIR`/`--basetemp` inside the repo.
- `swift build` needs `--disable-sandbox`. Never use `Bundle.module`; use `AppResources.url`.
- `check_simulation` reports `checked=False` in the packaged app (no Playwright in the
  bundle). That means unverified, not broken — the tool says so.

---

## 9. How to work

- **One task per session.** The pack exists so that starting fresh is cheap; use it. Do not
  grind the whole list in one context.
- **Write the failing end-to-end test first**, then fix. A fix without a run is a guess.
- **Report the blast radius before you edit**, then make the change.
- **Do not rebuild what exists.** FSRS-6, the knowledge graph, IRT/CAT, KST, the Socratic
  ladder and the attention reading are all implemented and tested.
- **Stop at 95 % confidence**, and say plainly what you could not verify.

## 10. Report back with

1. The end-to-end run transcript, step by step, with pass/fail and the evidence for each.
2. The root cause of the answer channel, and the diff that closed it.
3. Which artifacts now generate from an unseen topic, and which still fall back — with the
   reason string each fallback produces.
4. What you did **not** verify.
