"""The contract is generated from FastAPI, not declared a second time in prose.

Three checks, all cheap enough for every CI run:

1. the committed OpenAPI artifact and derived TypeScript types match a fresh build;
2. recorded request/response samples still fit that artifact and the live app;
3. streamed events carry the replay envelope (id + type + payload).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app import event_contract
from test_api import account, client, settings  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / 'tests' / 'fixtures' / 'contract_samples.json'
SCRIPT = ROOT / 'scripts' / 'openapi_contract.py'


def test_committed_artifact_and_generated_types_match_the_app():
    result = subprocess.run([sys.executable, str(SCRIPT), '--check'],
                            cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'OPENAPI_CONTRACT_OK' in result.stdout


def test_recorded_samples_match_live_responses(client):
    samples = json.loads(SAMPLES.read_text(encoding='utf-8'))
    for sample in samples['samples']:
        request = sample.get('request')
        response = client.request(sample['method'], sample['path'],
                                  json=request if isinstance(request, dict) else None)
        assert response.status_code == sample['status'], (
            f"{sample['name']}: {response.status_code} {response.text[:200]}")
        body = response.json()
        missing = sorted(set(sample['response_keys']) - set(body))
        assert not missing, f"{sample['name']}: response lost fields {missing}"


def test_envelope_helper_is_additive_and_replayable():
    legacy = {'type': 'tool_call', 'name': 'read_concept', 'id': 'call-1'}
    wrapped = event_contract.normalize(legacy, event_id='evt-1')
    assert event_contract.validate(wrapped)
    assert wrapped['id'] == 'evt-1'
    assert wrapped['type'] == 'tool_call'
    assert wrapped['name'] == 'read_concept'  # legacy fields survive
    assert wrapped['payload']['name'] == 'read_concept'
    assert event_contract.envelope('turn_end', {'reason': 'completed'}, event_id='evt-2') == {
        'id': 'evt-2', 'type': 'turn_end', 'payload': {'reason': 'completed'}}


def test_stream_events_carry_the_replay_envelope(client):
    headers, _ = account(client)
    response = client.post('/api/v1/agent/stream', headers=headers,
                           json={'message': 'Explain fractions briefly.'})
    assert response.status_code == 200, response.text
    blocks = [block for block in response.text.split('\n\n') if block.strip()]
    assert blocks, 'a turn must emit at least one event'
    for block in blocks:
        lines = block.splitlines()
        assert lines[0].startswith('event: ')
        event = json.loads(lines[1][len('data: '):])
        assert event_contract.validate(event), event
        assert event['type'] == lines[0][len('event: '):]
        assert 'type' not in event['payload'], 'payload carries data, not the discriminator'
    assert blocks[-1].splitlines()[0] == 'event: turn_end'
