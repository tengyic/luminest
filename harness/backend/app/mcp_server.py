"""A deliberately narrow MCP stdio server for Luminest.

Two things are true at once here:

* An external agent may **drive one learning session** by calling a small, explicit
  allowlist that proxies the existing HTTP API. State ownership stays in FastAPI:
  this process never opens the database, never imports the tool registry and never
  writes ``attempts`` or ``learning_states`` directly.
* An external agent may **read material** through local-first connectors, but only
  for an admin/teacher bearer token and only from a configured directory. Material
  tools are read-only and cannot appear on the teaching, scoring or state paths.

The 51+ ToolSpecs in ``toolbox.py`` are not mounted. They are a protected,
deterministic capability surface; handing them to an arbitrary MCP peer would move
the boundary that makes receipts unforgeable into another process.

No third-party MCP package is required. The stdio transport is newline-delimited
JSON-RPC 2.0, which is enough for ``initialize`` / ``tools/list`` / ``tools/call``
and keeps the harness installable offline.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

DEFAULT_BASE = 'http://127.0.0.1:8766'
ADMIN_ROLES = {'teacher', 'staff', 'admin'}
MAX_MATERIAL_BYTES = 256 * 1024


class ToolError(RuntimeError):
    """A named refusal that is safe to show to the calling agent."""


def _text_schema(properties: dict[str, dict[str, Any]], required: list[str]) -> dict[str, Any]:
    return {'type': 'object', 'properties': properties, 'required': required,
            'additionalProperties': False}


SESSION_TOOLS: list[dict[str, Any]] = [
    {'name': 'luminest.register',
     'description': 'Create a learner session through the public API. No database access here.',
     'inputSchema': _text_schema({'name': {'type': 'string'}, 'email': {'type': 'string'},
                                  'password': {'type': 'string'}}, ['name', 'email', 'password'])},
    {'name': 'luminest.login',
     'description': 'Exchange credentials for a bearer token through the public API.',
     'inputSchema': _text_schema({'email': {'type': 'string'}, 'password': {'type': 'string'}},
                                 ['email', 'password'])},
    {'name': 'luminest.me',
     'description': 'Read the current learner profile; the server remains the source of truth.',
     'inputSchema': _text_schema({'token': {'type': 'string'}}, ['token'])},
    {'name': 'luminest.next_question',
     'description': 'Ask the server for the next signed question receipt.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'mode': {'type': 'string'},
                                  'concept_id': {'type': 'string'}}, ['token'])},
    {'name': 'luminest.submit_attempt',
     'description': 'Submit one answer to the single scoring path, POST /attempts.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'question_id': {'type': 'string'},
                                  'option_id': {'type': 'string'}, 'receipt': {'type': 'string'},
                                  'client_event_id': {'type': 'string'},
                                  'elapsed_seconds': {'type': 'number'}},
                                 ['token', 'question_id', 'option_id', 'receipt', 'client_event_id'])},
    {'name': 'luminest.procedure_preview',
     'description': 'Preview the compiled lesson plan for a concept.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'concept_id': {'type': 'string'}},
                                 ['token', 'concept_id'])},
    {'name': 'luminest.procedure_start',
     'description': 'Start a lesson run; the server owns the run state.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'concept_id': {'type': 'string'}},
                                 ['token', 'concept_id'])},
    {'name': 'luminest.procedure_next_item',
     'description': 'Read the next committed block item and its question receipt.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'run_id': {'type': 'string'}},
                                 ['token', 'run_id'])},
    {'name': 'luminest.procedure_advance',
     'description': 'Advance a block after its attempts are recorded; the server enforces the gate.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'run_id': {'type': 'string'},
                                  'order': {'type': 'integer'}, 'outcome': {'type': 'string'},
                                  'seconds': {'type': 'integer'}, 'note': {'type': 'string'}},
                                 ['token', 'run_id', 'order'])},
    {'name': 'luminest.dashboard',
     'description': 'Read the learner dashboard from the server after a session.',
     'inputSchema': _text_schema({'token': {'type': 'string'}}, ['token'])},
]

MATERIAL_TOOLS: list[dict[str, Any]] = [
    {'name': 'materials.local_file',
     'description': 'Read a UTF-8 file from the configured local material root. Admin only, read only.',
     'inputSchema': _text_schema({'token': {'type': 'string'}, 'path': {'type': 'string'}},
                                 ['path'])},
]

TOOLS = SESSION_TOOLS + MATERIAL_TOOLS
TOOL_NAMES = {tool['name'] for tool in TOOLS}


class MCPServer:
    """A stateless JSON-RPC dispatcher over a small allowlist."""

    def __init__(self, base: str = DEFAULT_BASE, *, token: str = '',
                 material_root: str = '', transport: Callable[..., Any] | None = None):
        self.base = base.rstrip('/')
        self.token = token
        self.material_root = Path(material_root).resolve() if material_root else None
        self._transport = transport

    # ------------------------------------------------------------------ transport
    def _call_api(self, method: str, path: str, *, token: str = '',
                  payload: dict[str, Any] | None = None,
                  params: dict[str, Any] | None = None) -> Any:
        if self._transport is not None:
            return self._transport(method, path, token=token, payload=payload, params=params)
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover - the venv pins httpx
            raise ToolError('httpx is required for the Luminest MCP session bridge') from exc
        headers = {'Authorization': 'Bearer ' + (token or self.token)} if (token or self.token) else {}
        try:
            with httpx.Client(base_url=self.base, timeout=10.0, trust_env=False) as client:
                response = client.request(method, path, headers=headers, json=payload, params=params)
        except Exception as exc:  # noqa: BLE001 - a dead server is a named refusal
            raise ToolError(f'Luminest backend is unavailable at {self.base}: {exc}') from exc
        if response.status_code >= 400:
            detail = response.text[:300]
            try:
                detail = str(response.json().get('detail') or detail)
            except ValueError:
                pass
            raise ToolError(f'Luminest API {response.status_code}: {detail}')
        return response.json()

    # --------------------------------------------------------------------- tools
    def _require_admin(self, token: str) -> None:
        if not token and not self.token:
            raise ToolError('Material connectors deny by default: supply an admin bearer token')
        profile = self._call_api('GET', '/api/v1/me', token=token)
        role = str((profile.get('user') or {}).get('role') or profile.get('role') or '')
        if role not in ADMIN_ROLES:
            raise ToolError('Material connectors are admin/teacher only; this token is not')

    def _local_file(self, args: dict[str, Any]) -> dict[str, Any]:
        self._require_admin(args.get('token', ''))
        if self.material_root is None:
            raise ToolError('No material root is configured; set LUMINEST_MCP_MATERIAL_ROOT')
        relative = str(args.get('path') or '')
        if not relative or relative.startswith('/') or '..' in Path(relative).parts:
            raise ToolError('Material path escapes the configured root')
        target = (self.material_root / relative).resolve()
        if target != self.material_root and self.material_root not in target.parents:
            raise ToolError('Material path escapes the configured root')
        if not target.is_file():
            raise ToolError('No such material file')
        size = target.stat().st_size
        if size > MAX_MATERIAL_BYTES:
            raise ToolError(f'Material file exceeds {MAX_MATERIAL_BYTES} bytes')
        try:
            text = target.read_text(encoding='utf-8')
        except UnicodeDecodeError as exc:
            raise ToolError('Material file is not UTF-8 text') from exc
        return {'path': relative, 'text': text, 'bytes': size, 'writable': False}

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Dispatch one allowlisted tool. Unknown names are errors, never silent drops."""
        if name not in TOOL_NAMES:
            raise ToolError(f'Tool {name!r} is not in the Luminest MCP allowlist')
        required = set(next(t['inputSchema']['required'] for t in TOOLS if t['name'] == name))
        missing = sorted(required - set(args))
        if missing:
            raise ToolError(f'Missing required arguments: {missing}')
        token = str(args.get('token') or '')

        if name == 'luminest.register':
            return self._call_api('POST', '/api/v1/auth/register', payload={
                'name': args['name'], 'email': args['email'], 'password': args['password']})
        if name == 'luminest.login':
            return self._call_api('POST', '/api/v1/auth/login', payload={
                'email': args['email'], 'password': args['password']})
        if name == 'luminest.me':
            return self._call_api('GET', '/api/v1/me', token=token)
        if name == 'luminest.next_question':
            params = {key: args[key] for key in ('mode', 'concept_id') if args.get(key)}
            return self._call_api('GET', '/api/v1/questions/next', token=token, params=params)
        if name == 'luminest.submit_attempt':
            fields = ('question_id', 'option_id', 'receipt', 'client_event_id',
                      'elapsed_seconds', 'reasoning', 'confidence')
            return self._call_api('POST', '/api/v1/attempts', token=token,
                                  payload={key: args[key] for key in fields if key in args})
        if name == 'luminest.procedure_preview':
            return self._call_api('GET', f"/api/v1/procedure/{args['concept_id']}", token=token)
        if name == 'luminest.procedure_start':
            return self._call_api('POST', f"/api/v1/procedure/{args['concept_id']}/start",
                                  token=token, payload={})
        if name == 'luminest.procedure_next_item':
            return self._call_api('GET', f"/api/v1/procedure/runs/{args['run_id']}/next-item",
                                  token=token)
        if name == 'luminest.procedure_advance':
            fields = ('order', 'outcome', 'seconds', 'note')
            return self._call_api('POST', f"/api/v1/procedure/runs/{args['run_id']}/advance",
                                  token=token, payload={key: args[key] for key in fields if key in args})
        if name == 'luminest.dashboard':
            return self._call_api('GET', '/api/v1/dashboard', token=token)
        if name == 'materials.local_file':
            return self._local_file(args)
        raise ToolError(f'Tool {name!r} has no implementation')  # pragma: no cover

    # ------------------------------------------------------------------ JSON-RPC
    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Handle one JSON-RPC message. Notifications return None."""
        version = message.get('jsonrpc', '2.0')
        method = str(message.get('method') or '')
        message_id = message.get('id')

        def reply(result: Any) -> dict[str, Any]:
            return {'jsonrpc': version, 'id': message_id, 'result': result}

        def fail(code: int, text: str) -> dict[str, Any]:
            return {'jsonrpc': version, 'id': message_id,
                    'error': {'code': code, 'message': text}}

        if method == 'initialize':
            return reply({'protocolVersion': '2024-11-05',
                          'capabilities': {'tools': {'listChanged': False}},
                          'serverInfo': {'name': 'luminest', 'version': '1.0.0'}})
        if method in ('notifications/initialized', 'initialized'):
            return None
        if method == 'ping':
            return reply({})
        if method == 'tools/list':
            return reply({'tools': TOOLS})
        if method != 'tools/call':
            return fail(-32601, f'Method not found: {method}')
        if message_id is None:
            return None
        params = message.get('params') or {}
        name = str(params.get('name') or '')
        arguments = params.get('arguments') or {}
        if not isinstance(arguments, dict):
            return fail(-32602, 'tool arguments must be an object')
        try:
            result = self.call_tool(name, arguments)
        except ToolError as exc:
            return reply({'content': [{'type': 'text', 'text': str(exc)}], 'isError': True})
        except Exception as exc:  # noqa: BLE001 - the peer must see a reason, not a dead pipe
            return reply({'content': [{'type': 'text', 'text': f'MCP tool failed: {exc}'}],
                          'isError': True})
        return reply({'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=False)}],
                      'isError': False})

    def serve(self, stream_in=None, stream_out=None) -> int:
        """Run the stdio loop. A bad line is an error reply, never a process crash."""
        reader = stream_in or sys.stdin
        writer = stream_out or sys.stdout
        for line in reader:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError('a JSON-RPC message must be an object')
            except (ValueError, json.JSONDecodeError) as exc:
                writer.write(json.dumps({'jsonrpc': '2.0', 'id': None,
                                         'error': {'code': -32700, 'message': str(exc)}}) + '\n')
                writer.flush()
                continue
            response = self.handle(message)
            if response is not None:
                writer.write(json.dumps(response, ensure_ascii=False) + '\n')
                writer.flush()
        return 0


def server_from_env() -> MCPServer:
    return MCPServer(os.getenv('LUMINEST_MCP_BASE', DEFAULT_BASE),
                     token=os.getenv('LUMINEST_MCP_TOKEN', ''),
                     material_root=os.getenv('LUMINEST_MCP_MATERIAL_ROOT', ''))
