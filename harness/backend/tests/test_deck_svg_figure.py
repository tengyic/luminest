"""A generated figure survives into the editable deck.

The screenshot that started this work showed a FIGURE slide with a grey bar where a graph
belonged. Two bugs produced it: the enrichment step overwrote the deterministic SVG with a
photograph, and ``deck.from_presentation`` then dropped the figure entirely because
PowerPoint cannot carry a vector SVG. A photograph may sit beside the drawing, never in
its place, and the editable document keeps the vector.
"""

from __future__ import annotations

import copy

from app import deck
from app.harness import presentation

FIGURE_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 640 400' width='640' height='400'>"
    "<rect x='20' y='20' width='200' height='80' fill='#2f6f6b'/>"
    "<text x='20' y='130' font-size='14'>3 of 4</text></svg>"
)


def _presentation(*, with_photo: bool) -> dict:
    slides = [
        {'layout': 'title', 'title': 'Fractions', 'bullets': [], 'narration': 'Intro.',
         'speaker_notes': '', 'formula': '', 'citation': '', 'citation_url': ''},
        {'layout': 'figure', 'title': 'See it move', 'bullets': ['Watch the parts'],
         'narration': 'Watch what changes.', 'speaker_notes': '', 'formula': '',
         'citation': '', 'citation_url': '',
         'visual': {'type': 'generated_figure', 'svg': FIGURE_SVG,
                    'note': 'Drawn from the lesson material.'}},
    ]
    if with_photo:
        slides[1]['photo'] = {'type': 'photograph', 'url': '/api/v1/media/images/abc/bytes',
                              'sha256': 'a' * 64, 'alt': 'fraction bars', 'credit': 'CC'}
    return {'title': 'Fractions', 'slides': slides}


def test_figure_slide_keeps_its_svg_when_a_photo_is_attached():
    source = _presentation(with_photo=True)
    doc = deck.from_presentation(source, owner_id='teacher-1')
    figure = doc['slides'][1]
    svgs = [e for e in figure['elements'] if e['kind'] == 'svg']
    assert len(svgs) == 1, 'the generated figure must survive into the editable deck'
    assert 'viewBox=' in svgs[0]['svg']['markup']
    assert deck.validate_element(svgs[0]) == [], 'the svg element itself is storable'


def test_slide_svg_renders_the_figure_inside_the_deck_viewport():
    doc = deck.from_presentation(_presentation(with_photo=False), owner_id='teacher-1')
    rendered = deck.slide_svg(None, doc, doc['slides'][1]['id'])
    assert rendered is not None
    assert '<g transform="translate(' in rendered, 'the figure must be scaled into its slot'
    assert "<rect x=\"20\" y=\"20\"" in rendered, 'the figure geometry must be present'


def test_hostile_svg_is_refused_by_the_deck_validator():
    doc = deck.from_presentation(_presentation(with_photo=False), owner_id='teacher-1')
    figure = doc['slides'][1]
    element = next(e for e in figure['elements'] if e['kind'] == 'svg')
    element['svg']['markup'] = FIGURE_SVG.replace(
        '</svg>', "<script>alert(1)</script></svg>")
    problems = deck.validate_document(doc)
    assert any('svg.markup' in p for p in problems), problems


def test_rasterization_produces_png_bytes():
    from app.deck_svg_raster import rasterize
    data = rasterize(FIGURE_SVG)
    assert data and data[:8] == b'\x89PNG\r\n\x1a\n'
