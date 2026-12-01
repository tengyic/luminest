"""Guards for the restricted MCP bridge.

The important assertion is negative: the bridge must not become a generic bus. It
cannot enumerate ``toolbox.REGISTRY``, material tools cannot reach the scoring path,
and an admin check is enforced before any local file is read.
"""

from __future__ import annotations

import json

import pytest

from app.harness import toolbox
from app.mcp_server import MATERIAL_TOOLS, SESSION_TOOLS, TOOL_NAMES, MCPServer, ToolError


def _transport(calls, role='admin'):
    def fake(method, path, *, token='', payload=None, params=None):
        calls.append((method, path, token, payload, params))
        if path == '/api/v1/me':
            return {'role': role, 'user': {'role': role}}
        return {'ok': True, 'method': method, 'path': path, 'payload': payload or {}}
    return fake


def _result_text(response):
    assert response['result']['isError'] is False, response
    return json.loads(response['result']['content'][0]['text'])


def test_allowlist_is_not_the_internal_tool_registry():
    assert TOOL_NAMES.isdisjoint(set(toolbox.REGISTRY))
    assert not any(name.startswith('toolbox.') for name in TOOL_NAMES)
    # No material tool can name a write path, even indirectly through a description.
    for tool in MATERIAL_TOOLS:
        blob = json.dumps(tool).lower()
        assert '/attempts' not in blob and 'learning_states' not in blob
        assert 'read only' in blob or 'read-only' in blob


def test_jsonrpc_basics():
    server = MCPServer(transport=_transport([]))
    init = server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}})
    assert init['result']['protocolVersion'] == '2024-11-05'
    assert init['result']['capabilities']['tools'] == {'listChanged': False}
    assert server.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) is None
    assert server.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'ping'})['result'] == {}
    listed = server.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'})['result']['tools']
    assert {tool['name'] for tool in listed} == TOOL_NAMES
    assert len(SESSION_TOOLS) >= 8 and len(MATERIAL_TOOLS) == 1


def test_unknown_tool_is_a_named_error_not_a_generic_dispatch():
    server = MCPServer(transport=_transport([]))
    response = server.handle({'jsonrpc': '2.0', 'id': 7, 'method': 'tools/call',
                              'params': {'name': 'toolbox.check_understanding', 'arguments': {}}})
    assert response['result']['isError'] is True
    assert 'not in the Luminest MCP allowlist' in response['result']['content'][0]['text']


def test_session_tools_proxy_only_public_api_paths():
    calls = []
    server = MCPServer(transport=_transport(calls))
    body = _result_text(server.handle({
        'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call',
        'params': {'name': 'luminest.submit_attempt', 'arguments': {
            'token': 'tok', 'question_id': 'q1', 'option_id': 'o1',
            'receipt': 'r1', 'client_event_id': 'e1'}}}))
    assert body['path'] == '/api/v1/attempts'
    assert calls[0][0] == 'POST' and calls[0][2] == 'tok'
    assert set(calls[0][3]) == {'question_id', 'option_id', 'receipt', 'client_event_id'}
    calls.clear()
    _result_text(server.handle({'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call',
                                'params': {'name': 'luminest.next_question',
                                           'arguments': {'token': 'tok', 'mode': 'practice'}}}))
    assert calls[0][:2] == ('GET', '/api/v1/questions/next')
    assert calls[0][4] == {'mode': 'practice'}


def test_material_connector_denies_non_admins_and_stays_inside_root(tmp_path):
    secret = tmp_path / 'allowed.md'
    secret.write_text('local material', encoding='utf-8')
    outside = tmp_path.parent / 'outside.md'
    outside.write_text('not allowed', encoding='utf-8')
    calls = []

    learner = MCPServer(transport=_transport(calls, role='learner'), material_root=str(tmp_path))
    denied = learner.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                             'params': {'name': 'materials.local_file',
                                        'arguments': {'token': 'tok', 'path': 'allowed.md'}}})
    assert denied['result']['isError'] is True
    assert 'admin/teacher only' in denied['result']['content'][0]['text']
    assert not secret.read_text() == ''

    admin = MCPServer(transport=_transport(calls, role='admin'), material_root=str(tmp_path))
    ok = admin.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                       'params': {'name': 'materials.local_file',
                                  'arguments': {'token': 'tok', 'path': 'allowed.md'}}})
    assert _result_text(ok)['text'] == 'local material'

    escape = admin.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                           'params': {'name': 'materials.local_file',
                                      'arguments': {'token': 'tok', 'path': '../outside.md'}}})
    assert escape['result']['isError'] is True
    assert 'escapes the configured root' in escape['result']['content'][0]['text']


def test_material_connector_denies_by_default_without_a_token(tmp_path):
    server = MCPServer(transport=_transport([]), material_root=str(tmp_path))
    response = server.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                              'params': {'name': 'materials.local_file',
                                         'arguments': {'path': 'anything.md'}}})
    assert response['result']['isError'] is True
    assert 'deny by default' in response['result']['content'][0]['text']


def test_unavailable_backend_is_a_named_refusal_not_a_crash():
    def dead(*args, **kwargs):
        raise ToolError('Luminest backend is unavailable at http://127.0.0.1:9: refused')

    server = MCPServer(transport=dead)
    response = server.handle({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                              'params': {'name': 'luminest.me', 'arguments': {'token': 'tok'}}})
    assert response['result']['isError'] is True
    assert 'unavailable' in response['result']['content'][0]['text']


def test_stdio_loop_reports_bad_json_and_continues():
    import io

    server = MCPServer(transport=_transport([]))
    source = io.StringIO('{broken}\n' + json.dumps(
        {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}) + '\n')
    sink = io.StringIO()
    assert server.serve(source, sink) == 0
    lines = [json.loads(line) for line in sink.getvalue().splitlines()]
    assert lines[0]['error']['code'] == -32700
    assert lines[1]['result'] == {}
