"""A tutor turn is a conversation, not a fresh monologue.

The agent loop used to rebuild its prompt from durable harness memory only. That is
right for evidence, but it dropped what the teacher had just said, so a learner who
asked "what did you mean?" got a reply that contradicted the previous bubble. This
test pins a small recent transcript in the system framing and the wire-level
reasoning opt-out that keeps the added context from doubling latency.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.harness import provider
from app.main import create_app
from test_api import account  # noqa: F401 - shared fixture helper


def test_recent_turns_are_visible_and_normal_turns_skip_hidden_reasoning(tmp_path, monkeypatch):
    monkeypatch.setenv('HARNESS_ENV', 'test')
    monkeypatch.setenv('HARNESS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('HARNESS_TUTOR_PROVIDER', 'openai')
    monkeypatch.setenv('HARNESS_TUTOR_URL', 'https://provider.example.test/v1')
    monkeypatch.setenv('HARNESS_TUTOR_MODEL', 'test-model')
    monkeypatch.setenv('HARNESS_TUTOR_KEY', 'test-key-not-real')

    calls = []

    def fake(settings, messages, **kwargs):
        calls.append({'messages': messages, 'reasoning': kwargs.get('reasoning')})
        return {'content': 'Got it: BLUEBERRY.' if len(calls) == 1 else 'You said BLUEBERRY.',
                'tool_calls': [], 'finish_reason': 'stop', 'usage': {}, 'reasoning': None}

    monkeypatch.setattr(provider, 'chat_tools', fake)
    with TestClient(create_app(Settings.from_env())) as wired:
        headers, _ = account(wired, 'memory')
        body = {'message': 'Remember BLUEBERRY',
                'context': {'concept_id': 'fractions', 'role': 'learner'}}
        assert wired.post('/api/v1/agent/chat', headers=headers, json=body).status_code == 200
        body['message'] = 'What word did I give you?'
        result = wired.post('/api/v1/agent/chat', headers=headers, json=body)
        assert result.status_code == 200, result.text

    assert len(calls) == 2
    assert all(call['reasoning'] == 'off' for call in calls)
    second_system = str(calls[1]['messages'][0]['content'])
    assert 'RECENT CONVERSATION' in second_system
    assert 'assistant: Got it: BLUEBERRY.' in second_system
    assert 'user: Remember BLUEBERRY' in second_system


def test_internal_procedure_copy_is_marked_never_quote():
    from app.harness.teaching.procedure import render_procedure_block

    block = {'enabled': True, 'concept_title': 'Fractions',
             'blocks': [{'order': 1, 'kind': 'diagnostic', 'minutes': 3,
                         'title': 'Quick check', 'purpose': 'check what is known',
                         'why': 'no evidence yet', 'artifact': {'kind': 'questions'},
                         'surface': 'chat'}],
             'skipped': [], 'budget_minutes': 10, 'total_minutes': 3}
    text = render_procedure_block(block)
    assert 'INTERNAL LESSON STATE - TRANSLATE, NEVER QUOTE' in text
