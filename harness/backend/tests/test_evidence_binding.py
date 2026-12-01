"""Published numbers must be bound to a commit that is actually on the branch.

The front-page README once advertised **2451 tests / 47-of-47 E2E** as the
project's evidence while both numbers were measured on ``feature/a11y-i18n``
at ``4a83d86`` -- a commit not reachable from ``main``, whose tree did not even
contain ``quality_gate.py``, ``alpha_e2e_gate.py`` or ``live_voice.py``. The
prose admitted the attribution, but the headline table still read as current
state. Spec §3.4 calls that fake completion.

This guard is the executable form of "no number without a binding":

* a claimed number must carry a commit in the same table row;
* the commit must exist in this clone and be an ancestor of ``HEAD``;
* the runner named beside it must exist in the tree at that commit;
* an off-branch measurement must be marked as such and must not appear in the
  authoritative evidence table.

It reads the README from the repository root when present. On branches that do
not carry the front page (this development branch), it reads the harness README
instead, so the guard is never vacuous.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
ROOT_README = REPO / 'README.md'
HARNESS_README = REPO / 'harness' / 'README.md'

#: Numbers that must never be published without an on-branch binding.
CLAIM_PATTERN = re.compile(r'(?P<value>\d[\d,]*\s*(?:/|passed|\s*of\s*)\s*\d[\d,]*|\b\d[\d,]{3,}\s+passed\b)')
COMMIT_PATTERN = re.compile(r'`([0-9a-f]{7,40})`')
RUNNERS = ('quality_gate.py', 'alpha_e2e_gate.py', 'live_voice.py')


def _readme() -> Path:
    path = ROOT_README if ROOT_README.is_file() else HARNESS_README
    assert path.is_file(), f'No README to bind: {ROOT_README} / {HARNESS_README}'
    return path


def _evidence_section(text: str) -> str:
    """Only the authoritative part of the testing-evidence section.

    An explicitly headed "Archived ... not reproducible" subsection is allowed
    to keep off-branch numbers and their original reproduction commands: it is
    history, not a claim about this tree. Everything *before* that heading is
    authoritative and is checked.
    """
    start = text.find('## Testing evidence')
    if start < 0:
        start = text.find('## Test evidence')
    assert start >= 0, 'README has no testing-evidence section'
    end = text.find('\n## ', start + 4)
    section = text[start:end if end > 0 else len(text)]
    archive = re.search(r'^#{3,4}\s+.*(archived|not reproducible|not on `main`)',
                        section, re.I | re.M)
    return section[:archive.start()] if archive else section


def _evidence_rows(text: str) -> list[str]:
    """Table rows inside the authoritative evidence section, excluding prose."""
    return [line for line in _evidence_section(text).splitlines()
            if line.startswith('|') and not re.match(r'^\|[\s:|-]+\|$', line)]


def test_every_evidence_row_binds_its_number_to_a_reachable_commit():
    rows = _evidence_rows(_readme().read_text(encoding='utf-8'))
    assert rows, 'no evidence rows found -- the guard must not be vacuous'
    for row in rows[1:]:  # first row is the header
        values = CLAIM_PATTERN.findall(row)
        if not values:
            continue
        commits = COMMIT_PATTERN.findall(row)
        assert commits, f'number {values[0]!r} has no commit binding: {row[:120]}'
        commit = commits[0]
        exists = subprocess.run(['git', 'cat-file', '-e', f'{commit}^{{commit}}'],
                                cwd=REPO, capture_output=True).returncode == 0
        assert exists, f'unknown commit {commit}'
        # The exact-list guard: an ancestor is reproducible from this branch; a
        # non-ancestor must be explicitly marked off-branch in the row itself.
        is_ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', commit, 'HEAD'],
                                     cwd=REPO, capture_output=True).returncode == 0
        marked_off_branch = bool(re.search(r'not (?:on|from) `?main|development branch|'
                                           r'shipping branch|not reproducible', row, re.I))
        assert is_ancestor or marked_off_branch, (
            f'{values[0]!r} at {commit} is neither on this branch nor marked off-branch')


def test_off_branch_numbers_do_not_lead_the_evidence_table():
    """The first data row must be measured on a commit reachable from HEAD."""
    rows = _evidence_rows(_readme().read_text(encoding='utf-8'))
    if len(rows) < 2:
        return
    first = rows[1]
    commits = COMMIT_PATTERN.findall(first)
    if not commits:
        return
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', commits[0], 'HEAD'],
                          cwd=REPO, capture_output=True).returncode == 0, (
        'The leading evidence row is off-branch; it cannot be the project\'s headline number')


def test_named_gate_runners_exist_when_claimed():
    """An authoritative evidence row may only cite runners present in this tree."""
    root = REPO / 'harness'
    rows = _evidence_rows(_readme().read_text(encoding='utf-8'))
    for name in RUNNERS:
        if any(re.search(rf'scripts/{re.escape(name)}', row) for row in rows):
            assert any(path.name == name for path in root.rglob(name)), (
                f'README authoritatively cites {name}, which is absent from this branch')


def test_off_branch_evidence_is_explicitly_archived():
    """If the README carries off-branch numbers, they need a marked archive."""
    rows = _evidence_rows(_readme().read_text(encoding='utf-8'))
    for row in rows:
        for commit in COMMIT_PATTERN.findall(row):
            is_ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', commit, 'HEAD'],
                                         cwd=REPO, capture_output=True).returncode == 0
            assert is_ancestor, f'unarchived off-branch commit {commit} in authoritative table: {row[:120]}'
