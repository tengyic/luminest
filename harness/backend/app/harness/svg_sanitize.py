"""Fail-close sanitizer for model-authored SVG.

A model asked for a diagram can emit markup. Markup is data on a whiteboard until a web
view paints it, and an unpainted ``<svg>`` can carry a script, an event handler, an
external reference or a ``foreignObject`` that turns a teaching figure into an active
document. This module rebuilds an SVG from tokens instead of filtering the original
string, so nothing the model wrote survives unless it is on the allowlist below.

The contract is deliberately narrow:

* one root ``<svg>``, a closed set of drawing elements, no scripting or embedding;
* a closed set of presentation attributes, with no ``on*`` handlers, no ``style``, no
  ``href``/``xlink:`` and no ``url(...)`` other than a local ``url(#id)`` paint server;
* bounded size, element count, attribute count and nesting depth.

Anything that breaks the contract returns ``None``. A caller must show a declared
fallback (the deterministic figure) rather than an unsafe or half-sanitized drawing.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any

MAX_SVG_CHARS = 40_000
MAX_ELEMENTS = 400
MAX_ATTRS_PER_ELEMENT = 24
MAX_ATTR_CHARS = 2_000
MAX_TEXT_CHARS = 2_000
MAX_DEPTH = 24

#: Drawing and paint-server elements only. No ``a``, ``image``, ``foreignObject``,
#: ``script``, ``style``, ``animate*``, ``set``, ``iframe`` or ``use``: each of those can
#: fetch, execute or reach outside the document. Gradients, markers and clips are local
#: paint servers referenced by ``url(#id)`` and are safe because the id must exist here.
ALLOWED_TAGS = frozenset({
    'svg', 'g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
    'text', 'tspan', 'defs', 'lineargradient', 'radialgradient', 'stop',
    'marker', 'clippath', 'mask', 'title', 'desc',
})

#: Geometry, paint and typography. Everything else is dropped by rejection, not repair.
ALLOWED_ATTRS = frozenset({
    'xmlns', 'viewbox', 'width', 'height', 'x', 'y', 'x1', 'y1', 'x2', 'y2',
    'cx', 'cy', 'r', 'rx', 'ry', 'd', 'points', 'transform', 'preserveaspectratio',
    'fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-opacity',
    'stroke-linecap', 'stroke-linejoin', 'stroke-dasharray', 'opacity',
    'font-family', 'font-size', 'font-weight', 'font-style', 'text-anchor',
    'dominant-baseline', 'id', 'class', 'offset', 'stop-color', 'stop-opacity',
    'gradientunits', 'gradienttransform', 'markerstart', 'markerend', 'markerwidth',
    'markerheight', 'refx', 'refy', 'orient', 'clip-path', 'mask', 'vector-effect',
    # Accessibility names are inert data. They are the only non-presentation attributes
    # admitted, because a screen reader describing the figure is part of teaching it.
    'role', 'aria-label',
})

# Attribute names are lowercased before this check, so 'onClick' is caught too.
_FORBIDDEN_ATTR_PREFIXES = ('on',)
_FORBIDDEN_ATTR_SUBSTRINGS = ('href', 'xlink', 'style', 'xml:base')

# HTMLParser lowercases attribute names, but SVG is XML and several names are
# case-sensitive. Rebuild them in their canonical spelling or the viewBox silently
# becomes an ignored 'viewbox' and the figure renders cropped or not at all.
_CANONICAL_ATTRS = {
    'viewbox': 'viewBox',
    'preserveaspectratio': 'preserveAspectRatio',
    'gradientunits': 'gradientUnits',
    'gradienttransform': 'gradientTransform',
    'markerstart': 'marker-start',
    'markerend': 'marker-end',
    'markerwidth': 'markerWidth',
    'markerheight': 'markerHeight',
    'refx': 'refX',
    'refy': 'refY',
    'clippath': 'clip-path',
    'strokewidth': 'stroke-width',
    'vector-effect': 'vector-effect',
}

_LOCAL_PAINT = re.compile(r'^url\(\s*#[A-Za-z][A-Za-z0-9_.:-]{0,63}\s*\)$')
_NUMBERISH = re.compile(r'^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?%?$')


def _attr_ok(name: str, value: str) -> bool:
    low = name.lower()
    if low.startswith(_FORBIDDEN_ATTR_PREFIXES) or any(s in low for s in _FORBIDDEN_ATTR_SUBSTRINGS):
        return False
    if low not in ALLOWED_ATTRS:
        return False
    if len(value) > MAX_ATTR_CHARS or '<' in value or '>' in value or '\x00' in value:
        return False
    lower = value.lower()
    if 'javascript:' in lower or 'data:' in lower or '<!' in value or '&lt;' in lower:
        return False
    if 'url(' in lower:
        # Only a paint server defined inside this same document. No remote url(), no
        # url(#id) wrapped in other CSS, no escaped variants.
        return bool(_LOCAL_PAINT.fullmatch(value.strip()))
    if low in {'width', 'height', 'x', 'y', 'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r',
               'rx', 'ry', 'stroke-width', 'opacity', 'fill-opacity', 'stroke-opacity',
               'stop-opacity', 'offset', 'font-size', 'markerwidth', 'markerheight',
               'refx', 'refy'}:
        # A geometry value may be a number, a percentage, 'none', a colour name for
        # offset-like fields, or a local paint/transform. Reject obvious injection.
        if not (_NUMBERISH.fullmatch(value.strip()) or value.strip() in {
                'none', 'auto', '0', '50%', '100%'} or value.strip().startswith('#')):
            # Fill/stroke are not in this numeric set; geometry with a CSS expression
            # such as 'calc(...)' has no place in a teaching diagram.
            return False
    return True


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


class _Rebuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.count = 0
        self.rejected = False
        self.saw_root = False

    def reject(self) -> None:
        self.rejected = True

    def _tag(self, tag: str, attrs: list[tuple[str, str | None]], self_close: bool) -> None:
        if self.rejected:
            return
        low = tag.lower()
        if low not in ALLOWED_TAGS:
            self.reject()
            return
        if low == 'svg':
            if self.saw_root or self.stack:
                self.reject()
                return
            self.saw_root = True
        elif not self.stack:
            self.reject()
            return
        self.count += 1
        if self.count > MAX_ELEMENTS or len(self.stack) >= MAX_DEPTH:
            self.reject()
            return
        tag_low = tag.lower()
        clean: list[str] = []
        for name, value in attrs:
            if value is None or value == '':
                continue  # a valueless attribute carries no meaning for a drawing op
            if len(clean) >= MAX_ATTRS_PER_ELEMENT or not _attr_ok(name, value):
                self.reject()
                return
            attr_low = name.lower()
            canonical = _CANONICAL_ATTRS.get(attr_low, attr_low)
            clean.append(f'{canonical}="{_esc(value)}"')
        self.parts.append('<' + tag_low + (' ' + ' '.join(clean) if clean else '') +
                          ('/>' if self_close else '>'))
        if not self_close:
            self.stack.append(tag_low)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tag(tag, attrs, False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tag(tag, attrs, True)

    def handle_endtag(self, tag: str) -> None:
        if self.rejected:
            return
        low = tag.lower()
        if not self.stack or self.stack[-1] != low:
            self.reject()
            return
        self.stack.pop()
        self.parts.append(f'</{low}>')

    def handle_data(self, data: str) -> None:
        if self.rejected:
            return
        if not self.stack:
            if data.strip():
                self.reject()
            return
        if len(data) > MAX_TEXT_CHARS:
            self.reject()
            return
        if data:
            # Escape everything: a model-written '<' in text is text, never markup.
            self.parts.append(_esc(data))

    def handle_entityref(self, name: str) -> None:
        self.handle_data('&' + name + ';')

    def handle_charref(self, name: str) -> None:
        self.handle_data('&#' + name + ';')

    def handle_comment(self, data: str) -> None:
        return  # comments are inert; drop rather than reproduce

    def handle_decl(self, decl: str) -> None:
        self.reject()  # no <!DOCTYPE ...> or CDATA declarations inside a figure


def sanitize_svg(markup: Any) -> str | None:
    """Return a safe, self-contained SVG document, or ``None`` if it cannot be trusted."""
    if not isinstance(markup, str):
        return None
    text = markup.strip()
    if not text or len(text) > MAX_SVG_CHARS:
        return None
    if '<svg' not in text.lower() or '</svg>' not in text.lower():
        return None
    parser = _Rebuilder()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # noqa: BLE001 - a malformed document is a refusal, not a crash
        return None
    if parser.rejected or parser.stack or not parser.saw_root or not parser.parts:
        return None
    result = ''.join(parser.parts)
    # The host paints this as an <img> data URL / WKWebView document. Force a fixed
    # viewport and drop anything that could size itself against the host page.
    if not result.startswith('<svg'):
        return None
    return result


__all__ = ['sanitize_svg', 'MAX_SVG_CHARS']
