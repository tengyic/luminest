"""Model-authored SVG is data, never an active document.

A figure is painted in a WebKit host beside lesson content. An unsanitized <svg> can
carry a script, an event handler, a foreignObject or a remote paint server; each of those
turns a teaching diagram into a document that can execute or phone home. These tests pin
the allowlist contract: safe drawings survive, hostile ones are refused outright.
"""

from __future__ import annotations

import pytest

from app.harness.svg_sanitize import sanitize_svg
from app.harness.visual_specs import clean_visual_payload

GOOD = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 640 400' "
    "role='img' aria-label='Fraction bar'>"
    "<rect x='10' y='10' width='200' height='40' fill='#3b82f6' stroke='#111'/>"
    "<text x='20' y='70' font-size='18'>3 of 4</text>"
    "<path d='M0 0 L10 10' stroke-width='2'/></svg>"
)


def _payload(markup: str) -> dict:
    return {'type': 'svg', 'title': 'Figure', 'spec': {'markup': markup}}


def test_a_safe_drawing_surviews_with_its_case_sensitive_attributes():
    out = sanitize_svg(GOOD)
    assert out is not None
    assert 'viewBox=' in out, 'HTMLParser lowercases names; viewBox must be restored'
    assert 'aria-label=' in out


@pytest.mark.parametrize('markup', [
    "<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
    "<svg onload='alert(1)'><rect x='1' y='2'/></svg>",
    "<svg><rect onclick='x()' x='1' y='2'/></svg>",
    "<svg><foreignObject><body xmlns='http://www.w3.org/1999/xhtml'>x</body></foreignObject></svg>",
    "<svg><image href='http://evil.example/x.png'/></svg>",
    "<svg><a xlink:href='http://evil.example'><rect/></a></svg>",
    "<svg><rect fill='url(http://evil.example/x)'/></svg>",
    "<svg><rect style='background:url(http://evil.example)'/></svg>",
    "<svg><!DOCTYPE svg><rect/></svg>",
    "<svg><animate attributeName='href' values='http://evil.example'/></svg>",
    "<svg><rect/><rect/></svg><svg><rect/></svg>",  # two roots
    "not an svg at all",
])
def test_hostile_markup_is_refused(markup):
    assert sanitize_svg(markup) is None, markup[:60]


def test_text_is_escaped_and_never_becomes_markup():
    out = sanitize_svg("<svg><text>&lt;script&gt;alert(1)&lt;/script&gt;</text></svg>")
    assert out is not None
    assert '<script>' not in out


def test_local_paint_server_is_allowed():
    out = sanitize_svg(
        "<svg><defs><linearGradient id='g'><stop offset='0%' stop-color='#fff'/>"
        "</linearGradient></defs><rect fill='url(#g)'/></svg>")
    assert out is not None
    assert 'url(#g)' in out


def test_visual_payload_validator_rejects_unsafe_svg():
    assert clean_visual_payload(_payload(GOOD)) is not None
    assert clean_visual_payload(_payload(
        "<svg onload='alert(1)'><rect/></svg>")) is None


def test_board_persists_only_the_sanitized_copy():
    cleaned = clean_visual_payload(_payload(GOOD + '<!-- comment -->'))
    assert cleaned is not None
    assert '<!--' not in cleaned['spec']['markup']
