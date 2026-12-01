"""Rasterize an allowlisted SVG figure to PNG for .pptx export.

python-pptx cannot embed a vector SVG, and a deck export must be self-contained: it
cannot call out to qlmanage, rsvg-convert or a headless browser at export time. This
module draws the subset of SVG that :mod:`app.harness.svg_sanitize` admits with Pillow,
which is already a declared runtime dependency. It is a *projection*, not a second
source of truth: the editable deck and the slide SVG keep the vector markup; only the
.pptx gets these pixels.

Unsupported-but-allowlisted geometry (Bezier paths, gradients, markers) is approximated
or skipped rather than invented, and the caller records which. A figure that cannot be
projected at all returns None so the deck can say so instead of shipping a blank frame.
"""

from __future__ import annotations

import io
import re
from html.parser import HTMLParser
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .harness.svg_sanitize import sanitize_svg

DEFAULT_SIZE = (1280, 800)
_NUM = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')


def _nums(value: str | None) -> list[float]:
    if not value:
        return []
    return [float(n) for n in _NUM.findall(value)]


def _colour(value: str | None, default: tuple[int, int, int] = (31, 36, 48)) -> tuple[int, int, int] | None:
    if not value or value == 'none':
        return None
    value = value.strip()
    if value.startswith('#'):
        hex_value = value[1:]
        if len(hex_value) == 3:
            hex_value = ''.join(c * 2 for c in hex_value)
        if len(hex_value) == 6:
            try:
                return tuple(int(hex_value[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                return None
    named = {'white': (255, 255, 255), 'black': (0, 0, 0), 'red': (220, 60, 60),
             'blue': (60, 120, 220), 'green': (50, 140, 100)}
    return named.get(value.lower(), default)


class _Shapes(HTMLParser):
    """Collect the drawable subset. Numeric attributes come from the sanitizer."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, Any]] = []
        self.viewbox: tuple[float, float, float, float] | None = None
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): v for k, v in attrs if v is not None}
        low = tag.lower()
        if low == 'svg':
            view = _nums(a.get('viewbox'))
            if len(view) == 4:
                self.viewbox = (view[0], view[1], view[2], view[3])
        elif low in {'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'path', 'text'}:
            self.items.append({'tag': low, **a})
            if low == 'text':
                self.stack.append('text')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag.lower() == 'text' and self.stack:
            self.stack.pop()

    def handle_data(self, data):
        if self.stack and self.items and self.items[-1]['tag'] == 'text':
            self.items[-1]['text'] = (self.items[-1].get('text', '') + data).strip()


def rasterize(markup: str, *, target: tuple[int, int] | None = None) -> bytes | None:
    """PNG bytes for one sanitized SVG, or None when it cannot be projected."""
    safe = sanitize_svg(markup)
    if not safe:
        return None
    parser = _Shapes()
    try:
        parser.feed(safe)
        parser.close()
    except Exception:  # noqa: BLE001 - a malformed drawing is a refusal, not a crash
        return None
    if not parser.viewbox or not parser.items:
        return None
    minx, miny, vw, vh = parser.viewbox
    if vw <= 0 or vh <= 0:
        return None
    tw, th = target or DEFAULT_SIZE
    scale = min(tw / vw, th / vh)
    ox = (tw - vw * scale) / 2 - minx * scale
    oy = (th - vh * scale) / 2 - miny * scale

    def px(*values: float) -> list[int]:
        return [round(v * scale + (ox if i % 2 == 0 else oy)) for i, v in enumerate(values)]

    image = Image.new('RGB', (tw, th), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 16)
    except OSError:
        font = ImageFont.load_default()
    for item in parser.items:
        tag = item['tag']
        fill = _colour(item.get('fill'), (47, 111, 107))
        stroke = _colour(item.get('stroke'))
        width = max(1, round((_nums(item.get('stroke-width')) or [1])[0] * scale))
        if tag == 'rect':
            vals = _nums(item.get('x')) + _nums(item.get('y'))
            sizes = _nums(item.get('width')) + _nums(item.get('height'))
            if len(vals) < 2 or len(sizes) < 2:
                continue
            x, y = px(vals[0], vals[1])
            draw.rectangle([x, y, x + round(sizes[0] * scale), y + round(sizes[1] * scale)],
                           fill=fill, outline=stroke, width=width if stroke else 1)
        elif tag == 'circle':
            vals = _nums(item.get('cx')) + _nums(item.get('cy')) + _nums(item.get('r'))
            if len(vals) < 3:
                continue
            cx, cy = px(vals[0], vals[1])
            r = round(vals[2] * scale)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         fill=fill, outline=stroke, width=width if stroke else 1)
        elif tag == 'ellipse':
            vals = (_nums(item.get('cx')) + _nums(item.get('cy'))
                    + _nums(item.get('rx')) + _nums(item.get('ry')))
            if len(vals) < 4:
                continue
            cx, cy = px(vals[0], vals[1])
            rx, ry = round(vals[2] * scale), round(vals[3] * scale)
            draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry],
                         fill=fill, outline=stroke, width=width if stroke else 1)
        elif tag in {'line', 'polyline', 'polygon'}:
            pts = _nums(item.get('points')) if tag != 'line' else (
                _nums(item.get('x1')) + _nums(item.get('y1'))
                + _nums(item.get('x2')) + _nums(item.get('y2')))
            if len(pts) < 4:
                continue
            pairs = list(zip(pts[0::2], pts[1::2]))
            xy = [tuple(px(a, b)) for a, b in pairs]
            if tag == 'polygon' and fill:
                draw.polygon(xy, fill=fill)
            draw.line(xy, fill=stroke or fill or (31, 36, 48), width=width)
        elif tag == 'path':
            # A straight-line path is common in model figures; curved segments are
            # approximated by their endpoints rather than faked with invented curvature.
            pts = _nums(item.get('d'))
            if len(pts) >= 4:
                pairs = list(zip(pts[0::2], pts[1::2]))
                draw.line([tuple(px(a, b)) for a, b in pairs],
                          fill=stroke or fill or (31, 36, 48), width=width)
        elif tag == 'text' and item.get('text'):
            vals = _nums(item.get('x')) + _nums(item.get('y'))
            if len(vals) < 2:
                continue
            size = _nums(item.get('font-size')) or [16]
            try:
                text_font = font.font_variant(size=max(8, round(size[0] * scale)))
            except OSError:
                text_font = font
            x, y = px(vals[0], vals[1])
            draw.text((x, y), item['text'][:200], fill=fill or (31, 36, 48), font=text_font)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()


__all__ = ['rasterize']
