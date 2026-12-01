"""The depth report must tell the truth about generated courses."""

import json
import subprocess
import sys
from pathlib import Path

from app import courses, curriculum

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'curriculum_depth.py'


def _report():
    sys.path.insert(0, str(ROOT / 'scripts'))
    import curriculum_depth
    return curriculum_depth


def test_report_numbers_come_from_the_served_curriculum():
    mod = _report()
    report = mod.build_report()
    assert report['schema'] == 'luminfest.curriculum_depth/1'
    assert len(report['courses']) == len(courses.COURSES)

    expected_concepts = sum(curriculum.authored_share(spec.id)['concepts']
                            for spec in courses.COURSES)
    expected_written = sum(curriculum.authored_share(spec.id)['written_concepts']
                           for spec in courses.COURSES)
    assert report['totals']['concepts'] == expected_concepts
    assert report['totals']['with_worked_example'] == expected_written
    assert report['totals']['reviewed_concepts'] <= report['totals']['with_worked_example']
    assert report['totals']['with_misconception'] <= report['totals']['with_worked_example']
    graph = report['graph']
    assert graph['covered_by_a_lesson'] + graph['without_a_lesson'] == graph['graph_nodes']


def test_the_shortfall_is_visible_not_hidden():
    """If generated courses are thin, the report must say so in machine-readable form."""
    mod = _report()
    report = mod.build_report()
    thin = report['totals']['generated_without_depth']
    assert thin == sum(row['generated_without_depth'] for row in report['courses'])
    assert report['status'] == ('thin-generated-courses' if thin else 'covered')
    assert any('No learning-effectiveness gain is claimed' in note
               for note in report['limitations'])


def test_check_rejects_an_inflated_review_claim():
    mod = _report()
    report = mod.build_report()
    assert mod.check(report) == []
    report['courses'][0]['reviewed_concepts'] = report['courses'][0]['with_worked_example'] + 1
    assert any('reviewed depth without a worked example' in problem
               for problem in mod.check(report))


def test_cli_emits_json_and_a_check_flag():
    result = subprocess.run([sys.executable, str(SCRIPT), '--format', 'json', '--check'],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'CURRICULUM_DEPTH_REPORT_CONSISTENT' in result.stderr
    doc = json.loads(result.stdout)
    assert doc['schema'] == 'luminfest.curriculum_depth/1'
    assert 'totals' in doc and 'limitations' in doc
