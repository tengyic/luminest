"""The teacher must review its own content before the learner sees it.

Accuracy means the claim agrees with the material; precision means it is
specific enough to be checked. These tests pin both halves of that promise and,
more importantly, pin the refusal paths: an unreviewed turn is labelled, not
silently presented as checked.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.harness import provider
from app.harness.teaching.content_review import check, review, sources_from_events
from test_api import account  # noqa: F401 - shared fixture helper


SOURCE = ('A solution is accurate when its measured value agrees with the accepted '
          'value. It is precise when repeated measurements agree with each other. '
          'The accepted value in this experiment is 4.20 grams.')


class DummySettings:
    """Only ``available()`` is consulted on the refusal paths."""


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(provider, 'available', lambda settings: True)
    return DummySettings()


def answer(verdict, findings=(), revised_text=''):
    return {'content': None,
            'tool_calls': [{'id': 'c1', 'name': 'submit_review', 'arguments': {
                'verdict': verdict, 'findings': list(findings),
                'revised_text': revised_text}}],
            'finish_reason': 'tool_calls', 'usage': {}, 'reasoning': None}


def test_accuracy_flags_a_number_with_no_source_counterpart():
    findings = check('The accepted value is 9.10 grams.', [SOURCE])
    assert any(f.kind == 'unsupported_number' and '9.10' in f.detail for f in findings)


def test_precision_flags_a_vague_claim_where_the_source_is_exact():
    findings = check('The value is around some amount.', [SOURCE])
    assert any(f.kind == 'imprecise' for f in findings)


def test_an_exact_claim_backed_by_the_source_is_not_flagged():
    assert not check('The accepted value is 4.20 grams.', [SOURCE])


def test_no_source_is_not_a_pass():
    findings = check('Water boils at 100 degrees.', [])
    assert findings and findings[0].kind == 'no_source'


def test_no_model_is_a_declared_unverified_state():
    result = review(DummySettings(), 'The accepted value is 4.20 grams.', [SOURCE])
    assert result.verdict == 'unverified'
    assert result.reason == 'model-required'
    assert result.text == 'The accepted value is 4.20 grams.'


def test_a_clear_review_keeps_the_teachers_words(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: answer('ok'))
    result = review(configured, 'The accepted value is 4.20 grams.', [SOURCE])
    assert result.verdict == 'clear'
    assert result.text == 'The accepted value is 4.20 grams.'


def test_a_revision_comes_from_the_teacher_and_is_bounded(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: answer(
        'revise', [{'kind': 'wrong_value', 'detail': 'accepted value is 4.20'}],
        'The accepted value is 4.20 grams.'))
    result = review(configured, 'The accepted value is 9.10 grams.', [SOURCE])
    assert result.verdict == 'revised'
    assert result.text == 'The accepted value is 4.20 grams.'
    assert any(f.kind == 'wrong_value' for f in result.findings)


def test_a_revision_cannot_invent_a_new_number(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: answer(
        'revise', [], 'The accepted value is 7.77 grams.'))
    result = review(configured, 'The accepted value is 4.20 grams.', [SOURCE])
    assert result.verdict == 'unverified'
    assert result.reason == 'revision-refused'
    assert result.text == 'The accepted value is 4.20 grams.'


def test_a_broken_review_does_not_drop_the_turn(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: {'content': 'looks fine',
                                                                'tool_calls': []})
    result = review(configured, 'The accepted value is 4.20 grams.', [SOURCE])
    assert result.verdict == 'unverified'
    assert result.reason == 'review-malformed'
    assert result.text == 'The accepted value is 4.20 grams.'


def test_a_model_failure_is_named_not_silently_passed(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: None)
    result = review(configured, 'The accepted value is 4.20 grams.', [SOURCE])
    assert result.verdict == 'unverified' and result.reason == 'model-unavailable'


def test_review_tokens_are_metered(configured, monkeypatch):
    def fake(settings, messages, **kwargs):
        kwargs['usage_out'].update({'total_tokens': 17, 'outcome': 'ok'})
        return answer('ok')
    monkeypatch.setattr(provider, 'chat_tools', fake)
    usage = {}
    review(configured, 'The accepted value is 4.20 grams.', [SOURCE], usage_out=usage)
    assert usage['content_review_tokens'] == 17


def test_sources_come_from_tool_results_not_the_learner():
    events = [
        {'type': 'message_delta', 'text': 'the accepted value is 999 grams'},
        {'type': 'tool_result', 'name': 'read_concept', 'ok': False,
         'data': {'content': 'rejected material'}},
        {'type': 'tool_result', 'name': 'read_concept', 'ok': True,
         'data': {'content': SOURCE}},
    ]
    sources = sources_from_events(events)
    assert sources == [SOURCE]
    assert all('999' not in source for source in sources)


def test_artifact_tools_are_never_review_sources():
    """An interactive spec is the teacher's own output, not evidence for it."""
    events = [
        {'type': 'tool_result', 'name': 'emit_interactive', 'ok': True,
         'data': {'spec': {'title': 'Area explorer'}, 'content': SOURCE}},
        {'type': 'tool_result', 'name': 'whiteboard_write', 'ok': True,
         'data': {'content': SOURCE}},
    ]
    assert sources_from_events(events) == []


def test_to_dict_is_client_readable(configured, monkeypatch):
    monkeypatch.setattr(provider, 'chat_tools', lambda *a, **k: answer('ok'))
    payload = review(configured, 'The accepted value is 4.20 grams.', [SOURCE]).to_dict()
    assert set(payload) == {'verdict', 'findings', 'source_count', 'reason', 'trace'}
    assert payload['verdict'] == 'clear'


def test_a_live_turn_releases_only_the_reviewed_prose(tmp_path, monkeypatch):
    """End to end: a claimed value from a tool is corrected before the delta yields.

    The loop writes a wrong figure, the reviewer returns one bounded revision,
    and the client must see the corrected text in *both* the delta and the
    closing turn -- never the wrong draft.
    """
    from fastapi.testclient import TestClient
    from app.main import create_app

    monkeypatch.setenv('HARNESS_ENV', 'test')
    monkeypatch.setenv('HARNESS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('HARNESS_TUTOR_PROVIDER', 'openai')
    monkeypatch.setenv('HARNESS_TUTOR_URL', 'https://provider.example.test/v1')
    monkeypatch.setenv('HARNESS_TUTOR_MODEL', 'test-model')
    monkeypatch.setenv('HARNESS_TUTOR_KEY', 'test-key-not-real')
    steps = [
        {'content': None, 'tool_calls': [{'id': 't1', 'name': 'read_concept',
          'arguments': {'concept_id': 'fractions'}}], 'finish_reason': 'tool_calls',
         'usage': {}, 'reasoning': None},
        {'content': 'To add 2/3 and 1/4, use twentieths.', 'tool_calls': [],
         'finish_reason': 'stop', 'usage': {}, 'reasoning': None},
        answer('revise', [{'kind': 'wrong_unit', 'detail': 'lesson uses twelfths'}],
               'To add 2/3 and 1/4, use twelfths.'),
    ]
    seen = {'n': 0}

    def fake(settings, messages, **kwargs):
        index = min(seen['n'], len(steps) - 1)
        seen['n'] += 1
        return steps[index]

    monkeypatch.setattr(provider, 'chat_tools', fake)
    with TestClient(create_app(Settings.from_env())) as wired:
        headers, _ = account(wired, 'review')
        body = wired.post('/api/v1/agent/chat', headers=headers,
                          json={'message': 'What is the accepted value?'}).json()
        assert body['message'] == 'To add 2/3 and 1/4, use twelfths.'
        assert body['content_review']['verdict'] == 'revised'
        deltas = [event['text'] for event in body['events']
                  if event['type'] == 'message_delta']
        assert deltas == ['To add 2/3 and 1/4, use twelfths.']
        assert 'twentieths' not in body['message']
        assert all('twentieths' not in text for text in deltas)
