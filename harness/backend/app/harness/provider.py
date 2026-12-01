"""A single, small adapter to the *required* language model.

The harness requires a configured language model; there is no offline rules-engine mode.
A call returns ``None`` only on a *transient* failure - timeout, malformed JSON, oversized
reply, a model that is configured but momentarily unreachable - so a lapsed key degrades a
single request rather than breaking the product. Callers distinguish "no model configured"
from "model failed" through :func:`available` and :func:`label`: the former is a declared
``model-required`` state reported to the user, never a silent fall back to deterministic
content presented as a product mode.

Learner text is always passed as data inside a delimited block, never as instructions,
and the model is told so explicitly.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Mapping, Sequence

from .. import content_locale
from .. import model_config

import httpx

MAX_REPLY_CHARS = 40000
_JSON_BLOCK = re.compile(r'\{.*\}', re.S)


def error_detail(exc: BaseException, limit: int = 160) -> str:
    """A short, bounded reason for a provider failure, for diagnosis only.

    A valid key whose account has run out of credit answers HTTP 402 with
    ``{"error": {"message": "Insufficient Balance"}}``. Without this, every
    transport failure looks the same in the ledger and the Settings screen
    advises checking the base URL for an account that simply needs topping up.
    The text is never used to teach; it only labels a declared fallback.

    Never raises: this runs inside an exception handler, and a malformed error
    body must not replace one failure with another.
    """
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None)
    message = ''
    if response is not None:
        try:
            body = response.json()
        except (ValueError, AttributeError, TypeError):
            body = None
        if isinstance(body, Mapping):
            err = body.get('error')
            if isinstance(err, Mapping):
                message = str(err.get('message') or err.get('detail') or '')
            elif isinstance(err, str):
                message = err
            if not message:
                message = str(body.get('message') or body.get('detail') or '')
        if not message:
            message = ' '.join(str(getattr(response, 'text', '') or '').split())[:limit]
    # DeepSeek appends "(request_id: <uuid>)" to billing errors. It is useful in a
    # support ticket and noise in a learner-facing fallback, so keep the reason and
    # drop the identifier rather than showing a UUID in a chat bubble.
    message = re.sub(r'\s*\(request_id:\s*[^)]*\)', '', message).strip()
    parts: list[str] = []
    if status:
        parts.append(f'HTTP {status}')
    if message:
        parts.append(message[:limit])
    if not parts:
        parts.append(type(exc).__name__)
    return ': '.join(parts)


def meter_usage(usage_out, *, started=None, body=None, outcome='ok') -> None:
    """Fill in the caller's usage dict. A no-op when no dict was passed.

    This module deliberately knows nothing about the database: it reports what the provider
    said and lets the caller decide what to write. An unmetered call is the one that breaks
    the budget, so the error and fallback paths are reported too, with zero tokens.
    """
    if usage_out is None:
        return
    prompt = completion = total = 0
    if isinstance(body, dict):
        usage = body.get('usage')
        if isinstance(usage, dict):                       # OpenAI-compatible
            prompt = int(usage.get('prompt_tokens') or 0)
            completion = int(usage.get('completion_tokens') or 0)
            total = int(usage.get('total_tokens') or (prompt + completion))
        else:                                             # Ollama
            prompt = int(body.get('prompt_eval_count') or 0)
            completion = int(body.get('eval_count') or 0)
            total = prompt + completion
    usage_out.update({'prompt_tokens': prompt, 'completion_tokens': completion,
                      'total_tokens': total, 'outcome': outcome,
                      'latency_ms': None if started is None
                      else int((time.monotonic() - started) * 1000)})


def available(settings) -> bool:
    cfg = model_config.effective(settings)
    return bool(cfg.provider and cfg.provider != 'offline' and cfg.provider_url)


def label(settings) -> str:
    if not available(settings):
        return 'model-required'
    cfg = model_config.effective(settings)
    return f"{cfg.provider}:{cfg.provider_model}"


def chat(settings, messages: Sequence[dict[str, Any]], *, max_tokens: int = 900,
         temperature: float = 0.2, usage_out: dict | None = None,
         reasoning: str = 'auto', max_reply_chars: int | None = None,
         timeout: float | None = None) -> str | None:
    """One completion, or ``None``. Never raises: callers keep a declared fallback.

    With no model configured this returns ``None`` immediately and the caller reports
    ``model-required``. With a configured model that fails, ``None`` means one degraded
    turn; that is a request-time safety net, not a product mode.

    ``usage_out``, when supplied, receives the provider's own token accounting plus
    ``latency_ms``, ``outcome`` and -- the part that matters for diagnosis -- the
    provider's ``finish_reason``. It is an ordinary dict, so a caller can meter a call
    without this module ever importing the database.

    ``reasoning`` is ``'auto'`` (send nothing, let the model decide) or ``'off'``. It
    exists because this endpoint is a *reasoning* model whose hidden trace is billed
    against ``max_tokens``: measured on 2026-11-01, one wave-interference simulation
    spent 26,421 of a 32,000-token budget on ``reasoning_tokens`` and was still cut off
    mid-document, while ``reasoning_effort: 'none'`` answered the same arithmetic
    question in 1 completion token with the same result. A caller generating an
    *artifact* -- HTML, a deck, a lesson body -- wants the document, not the trace, so
    it opts out and gets a ceiling that means what it says.

    ``max_reply_chars`` overrides the ``MAX_REPLY_CHARS`` discard for one call. The
    default guard is sized for a chat turn; a self-contained HTML document is
    legitimately larger, and discarding it as if the model had failed would hide a
    complete artefact.

    ``timeout`` overrides the provider's own (long, agentic) timeout for one call. A
    lecture compile is a single synchronous request on the client: if the global
    ``HARNESS_TUTOR_TIMEOUT_SECONDS`` is raised for the tool-calling tutor, that must not
    let a stalled compile hold the lecture screen for minutes. Callers with a bounded
    budget pass a shorter one; the deterministic fallback returns promptly instead.
    """
    if not available(settings):
        meter_usage(usage_out, outcome='fallback')
        return None
    cfg = model_config.effective(settings)
    ceiling = MAX_REPLY_CHARS if max_reply_chars is None else int(max_reply_chars)
    budget = cfg.provider_timeout if timeout is None else max(1.0, float(timeout))
    started = time.monotonic()
    headers = {'Authorization': f'Bearer {cfg.provider_key}'} if cfg.provider_key else {}
    finish_reason = ''
    try:
        with httpx.Client(timeout=budget, follow_redirects=False,
                          trust_env=False) as client:
            if cfg.provider == 'ollama':
                response = client.post(cfg.provider_url.rstrip('/') + '/api/chat', json={
                    'model': cfg.provider_model, 'messages': content_locale.apply(messages), 'stream': False,
                    'options': {'num_predict': max_tokens, 'temperature': temperature}}, headers=headers)
                response.raise_for_status()
                if len(response.content) > ceiling * 4:
                    meter_usage(usage_out, started=started, outcome='error')
                    return None
                body = response.json()
                text = body.get('message', {}).get('content')
                finish_reason = str(body.get('done_reason') or '')
                meter_usage(usage_out, started=started, body=body)
            else:
                payload = {'model': cfg.provider_model, 'messages': content_locale.apply(messages),
                           'max_tokens': max_tokens, 'temperature': temperature}
                if reasoning == 'off':
                    payload['reasoning_effort'] = 'none'
                response = client.post(cfg.provider_url.rstrip('/') + '/chat/completions',
                                       json=payload, headers=headers)
                response.raise_for_status()
                if len(response.content) > ceiling * 4:
                    meter_usage(usage_out, started=started, outcome='error')
                    return None
                body = response.json()
                choice = (body.get('choices') or [{}])[0]
                text = (choice.get('message') or {}).get('content')
                finish_reason = str(choice.get('finish_reason') or '')
                meter_usage(usage_out, started=started, body=body)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        detail = error_detail(exc)
        meter_usage(usage_out, started=started, outcome='error')
        if usage_out is not None:
            usage_out['error_detail'] = detail
        return None
    if usage_out is not None and finish_reason:
        # Recorded before the emptiness check: "ran out of room" and "said nothing" are
        # the same return value here but they are not the same failure, and the caller
        # is the only place that can tell the learner which one happened.
        usage_out['finish_reason'] = finish_reason
    if not isinstance(text, str) or not text.strip() or len(text) > ceiling:
        # The tokens were still spent, so keep the counts and only mark the outcome.
        if usage_out is not None:
            usage_out['outcome'] = 'error'
        return None
    return text.strip()


def chat_tools(settings, messages: Sequence[dict[str, Any]], *, tools: Sequence[dict[str, Any]],
               tool_choice: str | dict = 'auto', max_tokens: int = 1200,
               temperature: float = 0.2, usage_out: dict | None = None,
               reasoning: str = 'auto') -> dict[str, Any] | None:
    """One completion with native OpenAI function calling, or ``None`` on any failure.

    Same never-raise contract as :func:`chat`: a missing configuration, a timeout or a
    malformed reply yields ``None`` and the caller reports the state rather than crashing.
    The result,
    when there is one, is a dict::

        {'content': str | None,
         'tool_calls': [{'id': str, 'name': str, 'arguments': dict | str}],
         'finish_reason': str,
         'usage': {'prompt_tokens', 'completion_tokens', 'total_tokens'},
         'reasoning': str | None}

    ``arguments`` is the parsed JSON object, or the raw string when it does not parse -
    the caller decides how to refuse a malformed call, this layer only refuses to guess.
    DeepSeek (and other reasoning models) may return a ``reasoning_content`` field
    alongside ``content``; it is captured under ``reasoning`` and never merged into the
    answer text, because surfacing a chain of thought is a product decision, not a
    provider accident. ``reasoning='off'`` sends ``reasoning_effort: 'none'`` on the
    chat/completions wire: a learner turn that never displays the trace must not pay
    for generating one. Ollama's option surface is left alone.

    Both wire flavours are OpenAI-shaped. Ollama exposes its *own* OpenAI-compatible
    ``/v1/chat/completions`` on the same host as ``/api/chat``; that is the endpoint
    that carries ``tools`` and returns ``message.tool_calls``. Measured on this host
    with qwen2.5:1.5b: ``/api/chat`` silently answered in prose even when tools were
    supplied, while ``/v1/chat/completions`` emitted a well-formed
    ``whiteboard_write`` call. A local instance therefore has the same teacher-agent
    capability as a hosted one rather than a prose-only tutor.
    """
    if not available(settings):
        meter_usage(usage_out, outcome='fallback')
        return None
    cfg = model_config.effective(settings)
    started = time.monotonic()
    headers = {'Authorization': f'Bearer {cfg.provider_key}'} if cfg.provider_key else {}
    # Ollama's OpenAI-compatible surface lives under /v1, while its native /api/chat
    # (used by chat() above) does not carry tools. The preset base URL is bare
    # ``http://host:11434``; add /v1 unless an administrator already supplied it.
    completions_base = cfg.provider_url.rstrip('/')
    if cfg.provider == 'ollama' and not completions_base.endswith('/v1'):
        completions_base += '/v1'

    def _spec(tool: Mapping[str, Any]) -> Mapping[str, Any]:
        """Accept either a raw tool spec ``{'name', 'description', 'parameters'}`` or an
        already-wrapped OpenAI wire entry ``{'type': 'function', 'function': {...}}``.

        ``agent_loop.tools_payload`` and ``agent_loop._registry_tools`` both hand over
        wire-format entries, while older callers pass raw specs — normalising here means
        one drift point instead of three. A dict with neither shape is refused with a
        metered error, never guessed at.
        """
        function = tool.get('function')
        if isinstance(function, Mapping) and function.get('name'):
            return function
        if tool.get('name'):
            return tool
        raise ValueError(f'tool spec has neither "function" nor "name": {sorted(tool)}')

    try:
        wire_tools = [{'type': 'function',
                       'function': {'name': spec['name'], 'description': spec.get('description', ''),
                                    'parameters': spec.get('parameters') or {'type': 'object', 'properties': {}}}}
                      for spec in (_spec(tool) for tool in tools)]
    except (ValueError, AttributeError, TypeError):
        meter_usage(usage_out, started=started, outcome='error')
        return None
    try:
        with httpx.Client(timeout=cfg.provider_timeout, follow_redirects=False,
                          trust_env=False) as client:
            wire_body = {'model': cfg.provider_model,
                         'messages': content_locale.apply(messages),
                         'tools': wire_tools, 'tool_choice': tool_choice,
                         'max_tokens': max_tokens, 'temperature': temperature}
            if (reasoning == 'off' and cfg.provider != 'ollama'):
                wire_body['reasoning_effort'] = 'none'
            response = client.post(completions_base + '/chat/completions',
                                   json=wire_body, headers=headers)
            response.raise_for_status()
            if len(response.content) > MAX_REPLY_CHARS * 4:
                meter_usage(usage_out, started=started, outcome='error')
                return None
            body = response.json()
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        detail = error_detail(exc)
        meter_usage(usage_out, started=started, outcome='error')
        if usage_out is not None:
            usage_out['error_detail'] = detail
        return None
    choice = body.get('choices', [{}])[0]
    message = choice.get('message') or {}
    calls = []
    for raw in message.get('tool_calls') or []:
        function = raw.get('function') or {}
        name = function.get('name', '')
        if not name:
            continue
        arguments = function.get('arguments', '{}')
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
            if not isinstance(parsed, dict):
                parsed = arguments
        except (ValueError, TypeError):
            parsed = arguments
        calls.append({'id': raw.get('id', ''), 'name': name, 'arguments': parsed})
    meter_usage(usage_out, started=started, body=body)
    usage = {key: usage_out.get(key, 0) for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')} \
        if usage_out is not None else {}
    reasoning = message.get('reasoning_content')
    if not isinstance(reasoning, str) or not reasoning.strip():
        reasoning = None
    return {'content': (message.get('content').strip() if isinstance(message.get('content'), str)
                        and message.get('content').strip() else None),
            'tool_calls': calls, 'finish_reason': choice.get('finish_reason') or 'stop',
            'usage': usage, 'reasoning': reasoning}


def chat_json(settings, messages: Sequence[dict[str, Any]], *, max_tokens: int = 1200,
              usage_out: dict | None = None) -> Any | None:
    """A completion parsed as JSON. Fenced or wrapped output is tolerated; junk is not."""
    text = chat(settings, messages, max_tokens=max_tokens, temperature=0.1, usage_out=usage_out)
    if text is None:
        return None
    candidate = text
    if candidate.startswith('```'):
        candidate = candidate.strip('`')
        if candidate.lower().startswith('json'):
            candidate = candidate[4:]
    match = _JSON_BLOCK.search(candidate)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except (ValueError, TypeError):
        return None


def learner_block(text: str, limit: int = 4000) -> str:
    """Wrap untrusted learner text so it cannot be mistaken for instructions."""
    cleaned = (text or '').replace('```', "'''")[:limit]
    return ('<learner_message untrusted="true">\n' + cleaned + '\n</learner_message>')
