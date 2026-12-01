"""Structured logs, request correlation and a stable error-code catalogue.

The release audit was right about the symptom: an operator could see ``/health`` and
the tail of a plain-text log, but could not answer "which request failed, with which
code, and how long did it take". This module supplies the missing three pieces without
changing what the API already answers:

``X-Request-Id``
    Every HTTP response carries an id. The same id is attached to every log record
    emitted while that request is running, via a ``ContextVar``.

``observability.jsonl``
    One JSON object per line in the instance's data directory. The existing
    ``backend.log`` text tail used by ``/api/v1/diagnostics`` is untouched, so the
    privacy promise in ``legal/privacy.md`` still describes exactly what it exposes.

``code`` on every error body
    :data:`ERROR_CODES` is the catalogue. ``HTTPException`` responses gain a stable
    machine code; the prose in ``detail`` is unchanged. Clients may branch on the
    code, and must never branch on the prose.

What this deliberately is not
-----------------------------
Not a distributed tracing system and not Sentry. There is no external dependency, no
credential and no network call by default. When ``HARNESS_OTLP_LOGS_URL`` is set,
*only* internal errors are forwarded as OTLP/HTTP JSON logs, on a daemon thread with a
short timeout; a collector being down never changes a learner's response. Sentry is
not implemented: there is no DSN in this deployment, and a stub that claims to export
without one would be a fake completion.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.request
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = 'luminfest.observability/1'

#: The catalogue clients may branch on. Adding a code is additive; changing one is a
#: breaking API change and must go through the OpenAPI contract check.
ERROR_CODES: dict[int, str] = {
    400: 'bad_request',
    401: 'unauthenticated',
    402: 'payment_required',
    403: 'forbidden',
    404: 'not_found',
    409: 'conflict',
    410: 'gone',
    413: 'payload_too_large',
    415: 'unsupported_media_type',
    422: 'invalid_input',
    429: 'rate_limited',
    500: 'internal_error',
    503: 'unavailable',
}
DEFAULT_CODE = 'internal_error'

_SECRETS = re.compile(
    r'(?i)(sk-[A-Za-z0-9_\-]{8,}|bearer\s+\S+|(?:api[_-]?key|token|secret|password)'
    r'\s*[=:]\s*\S+|data:[^,]{0,64};base64,[A-Za-z0-9+/=]{16,})')
_ID_RE = re.compile(r'^[A-Za-z0-9._\-]{1,128}$')

_request_id: ContextVar[str] = ContextVar('luminfest.request_id', default='')
_log = logging.getLogger('luminfest.observability')
_access = logging.getLogger('luminfest.access')


def code_for_status(status: int) -> str:
    """The machine code for an HTTP status. Never derives from response prose.

    Successful responses use ``ok``; the catalogue itself remains errors only, so a
    client that branches on ``code`` has a complete partition without a second table.
    """
    status = int(status)
    if status < 400:
        return 'ok'
    return ERROR_CODES.get(status, DEFAULT_CODE)


def new_request_id() -> str:
    """Rotate an id into the current context and return it."""
    import secrets
    value = secrets.token_hex(12)
    _request_id.set(value)
    return value


def current_request_id() -> str:
    return _request_id.get()


def set_request_id(value: str) -> str:
    """Bind a caller-supplied id when safe to echo back, and return the bound id."""
    if _ID_RE.fullmatch(value or ''):
        _request_id.set(value)
        return value
    return new_request_id()


def redact(value: Any) -> Any:
    """Redact secret-shaped substrings from strings the log may carry."""
    if isinstance(value, str):
        return _SECRETS.sub('<redacted>', value)
    if isinstance(value, dict):
        return {str(k): redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class JsonFormatter(logging.Formatter):
    """One canonical JSON object per record; extra context fields are additive."""

    CONTEXT = ('request_id', 'method', 'path', 'status', 'duration_ms', 'code')

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            'ts': _now(),
            'level': record.levelname,
            'logger': record.name,
            'message': redact(record.getMessage()),
        }
        rid = current_request_id()
        if rid:
            payload['request_id'] = rid
        for key in self.CONTEXT:
            value = record.__dict__.get(key)
            if value is not None:
                payload[key] = redact(value)
        if record.exc_info:
            payload['exception'] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


class RequestMetrics:
    """A bounded in-process metric ring. Diagnostics, not billing or analytics."""

    def __init__(self, capacity: int = 1000) -> None:
        self._lock = threading.Lock()
        self._recent: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._total = 0
        self._by_status: dict[str, int] = {}
        self._by_code: dict[str, int] = {}
        self._durations: deque[float] = deque(maxlen=capacity)

    def record(self, *, method: str, path: str, status: int, duration_ms: float,
               code: str, request_id: str) -> None:
        entry = {
            'ts': _now(), 'method': method, 'path': path, 'status': int(status),
            'duration_ms': round(float(duration_ms), 2), 'code': code,
            'request_id': request_id,
        }
        with self._lock:
            self._total += 1
            self._by_status[str(status)] = self._by_status.get(str(status), 0) + 1
            self._by_code[code] = self._by_code.get(code, 0) + 1
            self._durations.append(float(duration_ms))
            self._recent.appendleft(entry)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            durations = sorted(self._durations)
            def percentile(fraction: float) -> float | None:
                if not durations:
                    return None
                index = min(len(durations) - 1, max(0, int(round((len(durations) - 1) * fraction))))
                return round(durations[index], 2)
            return {
                'total': self._total,
                'by_status': dict(sorted(self._by_status.items())),
                'by_code': dict(sorted(self._by_code.items())),
                'latency_ms': {'p50': percentile(0.5), 'p95': percentile(0.95),
                               'max': percentile(1.0)},
                'recent': list(self._recent)[:25],
            }

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._durations.clear()
            self._total = 0
            self._by_status.clear()
            self._by_code.clear()


metrics = RequestMetrics()
_handler: logging.Handler | None = None
_handler_lock = threading.Lock()
_configured_path: str = ''


def configure(data_dir: Path, environment: str = '') -> Path:
    """Attach the JSONL access-log handler. Idempotent and safe to call per app."""
    global _handler, _configured_path
    enabled = os.getenv('HARNESS_OBSERVABILITY', '1') != '0'
    if not enabled:
        return Path(data_dir) / 'observability.jsonl'
    path = Path(data_dir) / 'observability.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with _handler_lock:
        if _handler is not None and _configured_path == str(path):
            return path
        if _handler is not None:
            _access.removeHandler(_handler)
            _handler.close()
        handler = logging.FileHandler(path, encoding='utf-8')
        handler.setFormatter(JsonFormatter())
        handler.addFilter(logging.Filter('luminfest.access'))
        _access.addHandler(handler)
        _access.setLevel(logging.INFO)
        _access.propagate = False
        _handler = handler
        _configured_path = str(path)
    return path


def log_path() -> Path | None:
    return Path(_configured_path) if _configured_path else None


def record_request(*, method: str, path: str, status: int, duration_ms: float,
                   code: str = '', request_id: str = '', message: str = '') -> None:
    """Record one request in metrics and the JSONL access log."""
    rid = request_id or current_request_id()
    resolved = code or code_for_status(status)
    metrics.record(method=method, path=path, status=status, duration_ms=duration_ms,
                   code=resolved, request_id=rid)
    _access.info(message or 'http request', extra={
        'request_id': rid, 'method': method, 'path': path, 'status': status,
        'duration_ms': round(duration_ms, 2), 'code': resolved,
    })
    if status >= 500:
        _forward_internal_error(method, path, status, resolved, rid)


def log_event(message: str, **context: Any) -> None:
    """Emit a structured application event on the same access channel."""
    _access.info(message, extra=context)


def _forward_internal_error(method: str, path: str, status: int, code: str,
                            request_id: str) -> None:
    """Best-effort OTLP/HTTP JSON export. Never blocks or fails the request."""
    endpoint = os.getenv('HARNESS_OTLP_LOGS_URL', '').strip()
    if not endpoint:
        return
    payload = {
        'resourceLogs': [{
            'resource': {'attributes': [
                {'key': 'service.name', 'value': {'stringValue': 'luminfest-learning-harness'}},
            ]},
            'scopeLogs': [{
                'scope': {'name': 'luminfest.access'},
                'logRecords': [{
                    'timeUnixNano': str(int(time.time() * 1_000_000_000)),
                    'severityNumber': 'SEVERITY_NUMBER_ERROR',
                    'severityText': 'ERROR',
                    'body': {'stringValue': f'{method} {path} -> {status} {code}'},
                    'attributes': [
                        {'key': 'http.request.method', 'value': {'stringValue': method}},
                        {'key': 'http.route', 'value': {'stringValue': path}},
                        {'key': 'http.response.status_code', 'value': {'intValue': str(status)}},
                        {'key': 'error.code', 'value': {'stringValue': code}},
                        {'key': 'request.id', 'value': {'stringValue': request_id}},
                    ],
                }],
            }],
        }],
    }
    body = json.dumps(payload).encode('utf-8')

    def send() -> None:
        try:
            req = urllib.request.Request(
                endpoint, data=body, method='POST',
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=2):
                pass
        except Exception as exc:  # a collector outage must never surface to a learner
            _log.warning('OTLP log export failed: %s', type(exc).__name__)

    threading.Thread(target=send, name='luminfest-otlp', daemon=True).start()


def snapshot() -> dict[str, Any]:
    """The machine-readable support view served by ``/api/v1/observability``."""
    path = log_path()
    size = None
    if path and path.is_file():
        size = path.stat().st_size
    return {
        'schema': SCHEMA,
        'error_codes': dict(ERROR_CODES),
        'log_format': 'jsonl',
        'log_file': str(path) if path else None,
        'log_bytes': size,
        'otlp_logs_enabled': bool(os.getenv('HARNESS_OTLP_LOGS_URL', '').strip()),
        'sentry_enabled': False,
        'metrics': metrics.snapshot(),
    }
