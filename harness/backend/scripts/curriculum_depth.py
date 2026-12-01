"""Reproducible report on teaching depth across every shipped course.

This is an honesty instrument, not a content generator. The 2026-12 readiness audit
claimed 2,041 generated concepts with no worked example and no misconception. Rather
than paste that number into a document where it would rot, this script derives it from
the same ``course_concepts`` data the API serves.

A generated concept with a two-block explanation and four questions is a real course
node, but it is not "reviewed depth". The report keeps those claims separate:

* ``reviewed`` -- a person wrote a worked example into the shipped pack;
* ``model_drafted`` -- depth exists but nobody has reviewed it;
* ``without_depth`` -- no worked example at all.

``--check`` verifies the report's internal contract, not that the gap is closed. A
course that claims reviewed depth without a worked example fails; a hidden or
miscounted depth claim fails. It does not fail merely because generated courses are
thin -- that is the state we are reporting, and pretending otherwise would be the
fake completion the spec forbids.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import courses, curriculum, knowledge_graph  # noqa: E402

SCHEMA = 'luminfest.curriculum_depth/1'
PACKS = Path(__file__).resolve().parents[1] / 'app' / 'curriculum_packs'


def _graph_coverage(lesson_ids: set[str]) -> dict[str, int]:
    """How many shipped graph nodes have no lesson in any course."""
    graphs = [knowledge_graph.load_pack(path)[0]
              for path in sorted(PACKS.glob('*.json'))]
    merged = knowledge_graph.combine(graphs)
    nodes = (set(merged.nodes) if isinstance(merged.nodes, (dict, set))
             else {getattr(node, 'id', None) for node in merged.nodes})
    nodes.discard(None)
    return {
        'graph_nodes': len(nodes),
        'covered_by_a_lesson': len(nodes & lesson_ids),
        'without_a_lesson': len(nodes - lesson_ids),
        'lessons_outside_the_graph': len(lesson_ids - nodes),
    }


def build_report() -> dict[str, Any]:
    per_course = []
    for spec in courses.COURSES:
        share = curriculum.authored_share(spec.id)
        entries = curriculum.course_concepts(spec.id)
        worked = sum(1 for entry in entries.values()
                     if any(str(block.get('kind')) == 'worked_example'
                            for block in (entry.get('blocks') or ())))
        misconception = sum(1 for entry in entries.values()
                            if any(str(block.get('kind')) == 'misconception'
                                   for block in (entry.get('blocks') or ())))
        generated = share['generated_concepts']
        with_depth = share['written_concepts']
        per_course.append({
            'course_id': spec.id,
            'concepts': share['concepts'],
            'generated_concepts': generated,
            'authored_concepts': share['authored_concepts'],
            'with_worked_example': worked,
            'with_misconception': misconception,
            'reviewed_concepts': share['reviewed_concepts'],
            'model_drafted_concepts': share['model_drafted_concepts'],
            'overlay_concepts': share['overlay_concepts'],
            'generated_without_depth': generated - (with_depth - share['reviewed_concepts']),
        })
    totals = {key: sum(row[key] for row in per_course) for key in per_course[0]
              if key != 'course_id'}
    review_coverage = (round(totals['reviewed_concepts'] / totals['concepts'], 4)
                       if totals['concepts'] else 0.0)
    lesson_ids = set()
    for spec in courses.COURSES:
        lesson_ids |= set(curriculum.course_concepts(spec.id))
    return {
        'schema': SCHEMA,
        'courses': per_course,
        'totals': totals,
        'graph': _graph_coverage(lesson_ids),
        'review_coverage': review_coverage,
        'status': 'thin-generated-courses' if totals['generated_without_depth'] else 'covered',
        'limitations': [
            'No worked example or misconception block is synthesised here: unverified '
            'teaching depth would violate spec §3.4.',
            'No learning-effectiveness gain is claimed. There are no external learners '
            'and no A/B result; /health reports the model state, not teaching efficacy.',
        ],
    }


def check(report: dict[str, Any]) -> list[str]:
    """Internal-consistency checks. Does not assert the gap is closed."""
    problems = []
    totals = report['totals']
    if totals['with_worked_example'] != totals['reviewed_concepts'] + totals['model_drafted_concepts']:
        problems.append('worked examples do not reconcile with reviewed + model_drafted')
    if totals['with_misconception'] > totals['with_worked_example']:
        problems.append('more misconceptions than worked examples: a depth claim is inflated')
    for row in report['courses']:
        if row['reviewed_concepts'] > row['with_worked_example']:
            problems.append(f"{row['course_id']}: reviewed depth without a worked example")
        if row['generated_without_depth'] < 0:
            problems.append(f"{row['course_id']}: negative without-depth count")
    graph = report['graph']
    if graph['covered_by_a_lesson'] + graph['without_a_lesson'] != graph['graph_nodes']:
        problems.append('graph coverage does not reconcile with the node count')
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--format', choices=('json', 'table'), default='table')
    parser.add_argument('--check', action='store_true',
                        help='fail when the report contradicts itself; does not require full coverage')
    args = parser.parse_args(argv)
    report = build_report()
    if args.format == 'json':
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        total = report['totals']
        print(f"{report['schema']}  status={report['status']}  "
              f"review_coverage={report['review_coverage']:.2%}")
        print(f"courses={len(report['courses'])} concepts={total['concepts']} "
              f"generated={total['generated_concepts']}")
        print(f"worked_example={total['with_worked_example']} "
              f"misconception={total['with_misconception']} "
              f"generated_without_depth={total['generated_without_depth']}")
        graph = report['graph']
        print(f"graph_nodes={graph['graph_nodes']} "
              f"without_a_lesson={graph['without_a_lesson']} "
              f"lessons_outside_graph={graph['lessons_outside_the_graph']}")
        for limitation in report['limitations']:
            print('  ! ' + limitation)
    if args.check:
        problems = check(report)
        if problems:
            print('FAIL ' + '; '.join(problems), file=sys.stderr)
            return 1
        print('CURRICULUM_DEPTH_REPORT_CONSISTENT', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
