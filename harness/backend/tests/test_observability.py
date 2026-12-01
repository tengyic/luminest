"""The release-audit observability gap: JSON logs, request ids and error codes."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core import observability
from test_api import account, client, settings  # noqa: F401 - shared fixtures/helper


def test_every_http_error_carries_a_stable_machine_code(client):
    """A 404 is no longer just prose: clients can branch on `code`."""
    response = client.get('/api/v1/definitely-not-a-route')
    assert response.status_code == 404
    body = response.json()
    assert body['code'] == 'not_found'
    assert isinstance(body['detail'], str)


def test_request_id_is_echoed_and_correlates_the_json_log(client, settings):
    response = client.get('/health')
    assert response.status_code == 200
    rid = response.headers.get('x-request-id')
    assert rid and len(rid) == 24

    path = settings.data_dir / 'observability.jsonl'
    assert path.is_file(), 'no structured access log was written'
    lines = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    match = [entry for entry in lines if entry.get('request_id') == rid]
    assert len(match) == 1
    entry = match[0]
    assert entry['status'] == 200
    assert entry['code'] == 'ok'
    assert entry['method'] == 'GET'
    assert 'duration_ms' in entry and entry['path'] == '/health'


def test_supplied_request_id_is_validated_before_it_is_echoed(client):
    unsafe = 'bad id with spaces\nand newline'
    response = client.get('/health', headers={'x-request-id': unsafe})
    assert response.status_code == 200
    rid = response.headers['x-request-id']
    assert rid != unsafe
    assert observability._ID_RE.fullmatch(rid)


def test_secret_shaped_text_is_redacted_in_json_logs(settings):
    observability.configure(settings.data_dir, 'test')
    observability.set_request_id('obs-test-1')
    observability.log_event('header Bearer abcdef12345678 and token=supersecret and sk-abcdefgh12345678')
    path = settings.data_dir / 'observability.jsonl'
    last = json.loads(path.read_text(encoding='utf-8').splitlines()[-1])
    assert '<redacted>' in last['message']
    assert 'abcdef12345678' not in last['message']
    assert 'supersecret' not in last['message']
    assert last['request_id'] == 'obs-test-1'


def test_metrics_snapshot_is_machine_readable(client, settings):
    for _ in range(3):
        client.get('/health')
    snapshot = observability.snapshot()
    assert snapshot['schema'] == 'luminfest.observability/1'
    assert snapshot['log_format'] == 'jsonl'
    assert snapshot['sentry_enabled'] is False
    assert snapshot['error_codes'][503] == 'unavailable'
    assert snapshot['metrics']['total'] >= 3
    assert snapshot['metrics']['latency_ms']['p95'] is not None
    assert snapshot['metrics']['by_status']['200'] >= 3
    assert any(entry['path'] == '/health' for entry in snapshot['metrics']['recent'])


def test_operator_endpoint_is_authenticated(client):
    assert client.get('/api/v1/observability').status_code in (401, 403)
    headers, _ = account(client)
    response = client.get('/api/v1/observability', headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['schema'] == observability.SCHEMA
    assert body['error_codes'] == {str(k): v for k, v in observability.ERROR_CODES.items()}
    assert 'recent' in body['metrics']


def test_otlp_export_forwards_internal_errors_only(monkeypatch, settings):
    """Opt-in export is real OTLP/HTTP JSON, and never runs on ordinary traffic."""
    received = []
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers['content-length'])
            received.append((self.path, self.rfile.read(length)))
            self.send_response(200)
            self.end_headers()
            done.set()

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv('HARNESS_OTLP_LOGS_URL', f'http://127.0.0.1:{server.server_port}/v1/logs')
        monkeypatch.setenv('NO_PROXY', '127.0.0.1,localhost')
        monkeypatch.setenv('no_proxy', '127.0.0.1,localhost')
        observability.record_request(method='GET', path='/health', status=200,
                                     duration_ms=1.0, request_id='r-ok')
        assert not done.wait(0.5)
        observability.record_request(method='GET', path='/api/v1/boom', status=500,
                                     duration_ms=2.0, request_id='r-fail')
        assert done.wait(5), 'OTLP collector never received the internal error'
        assert len(received) == 1
        path, payload = received[0]
        assert path == '/v1/logs'
        doc = json.loads(payload)
        record = doc['resourceLogs'][0]['scopeLogs'][0]['logRecords'][0]
        assert record['severityText'] == 'ERROR'
        assert {a['key'] for a in record['attributes']} >= {
            'error.code', 'http.route', 'http.response.status_code', 'request.id'}
    finally:
        server.shutdown()
        server.server_close()
        monkeypatch.delenv('HARNESS_OTLP_LOGS_URL', raising=False)
