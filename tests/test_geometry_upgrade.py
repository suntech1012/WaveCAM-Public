"""Synthetic millimetre fixtures for copper and nominal profile geometry."""
from dataclasses import replace
import math

import pytest
from shapely import Point as XY

from clearcam import dfm
from clearcam.copper import CHORD_MM, Components, build_copper, edge_minimum
from clearcam.dfm_nominal import nominal_contours
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point, Region


PEN = Aperture(10, "C", .2)
ARC = Draw(Point(2, 0), Point(0, 2), PEN, arc=True, center=Point(0, 0))


def points(*coords):
    return tuple(Point(*p) for p in coords)


def square(a, b):
    return points((a,a), (b,a), (b,b), (a,b), (a,a))


def top(**kwargs):
    return Layer("T", "顶层线路", **kwargs)


def gap_row(layer, limit):
    data = dict(source="synthetic", version="1", rules={
        "copper_gap": dict(enabled=True, min_mm=limit, clause="test")})
    row, = dfm.analyze(Board(layers=[layer]), data)
    return row


def macro(*atoms, rotation=0):
    return Flash(Point(10, 10), Aperture(11, "MACRO", 12, rotation=rotation,
                 macro_name="fixture", macro_geometry=atoms))


@pytest.mark.parametrize("atom,expected", [
    (("C", 1, 2, 0, 90), 1.5),
    (("R", 2, 1, 2, 0, 90), 1),
    (("P", ((1,-1), (3,0), (1,1), (1,-1)), 90), 1),
])
def test_rotation_about_macro_origin_then_flash_translation(atom, expected):
    flash = macro(atom, rotation=90)
    index = build_copper(top(flashes=[flash]))
    distance, feature = index.nearest(XY(6, 10))
    assert feature.flash is flash and not feature.approximate
    assert distance == pytest.approx(expected)


def test_parser_positive_union_and_disjoint_macro_islands():
    layer = GerberParser().parse(
        "%FSLAX36Y36*%%MOMM*%%AMTEST*21,1,2,2,0,0,0*1,1,2,1,0*1,1,2,5,0*%"
        "%ADD10TEST*%D10*X0Y0D03*M02*", "synthetic.gtl")
    index = build_copper(layer)
    assert not index.error and len(index.features) == 2
    assert all(f.approximate and f.flash is layer.flashes[0] for f in index.features)
    assert Components(index).minimum()[0] == pytest.approx(2, abs=CHORD_MM)
    assert index.nearest(XY(3, 0))[0] == pytest.approx(1, abs=CHORD_MM)


@pytest.mark.parametrize("atom", [
    ("C", -1, 0, 0, 0), ("C", 1, 0, 0, math.nan), ("R", 1, 0, 0, 0, 0),
    ("X", 1, 0, 0, 0), ("C", 1), ("P", ((0,0),(1,0),(1,1)), 0),
    ("P", ((0,0),(2,2),(0,2),(2,0),(0,0)), 0),
])
def test_bad_clear_atom_invalidates_layer(atom):
    clear = replace(macro(("C", 2, 0, 0, 0), atom), polarity="C")
    assert build_copper(top(flashes=[Flash(Point(0,0), PEN), clear])).error


def test_directed_sweeps_round_caps_and_full_circle():
    ccw = build_copper(top(draws=[ARC]))
    cw = build_copper(top(draws=[replace(ARC, clockwise=True)]))
    assert ccw.nearest(XY(2, -.5))[0] == pytest.approx(.4)
    assert ccw.nearest(XY(-2, 0))[0] == pytest.approx(math.sqrt(8)-.1)
    assert cw.nearest(XY(-2, 0))[0] == 0
    full = build_copper(top(draws=[replace(ARC, end=ARC.start)]))
    assert full.nearest(XY(0, 0))[0] == pytest.approx(1.9, abs=CHORD_MM)
    assert full.features[0].approximate
    assert full.features[0].surface().area == pytest.approx(.8*math.pi, abs=.002)


@pytest.mark.parametrize("changes", [
    dict(center=None), dict(center=Point(math.nan, 0)), dict(center=ARC.start),
    dict(end=Point(0, 2.1)), dict(end=Point(2.000001, 0)), dict(arc=False),
    dict(start=Point(5000,0), end=Point(5000,0)), dict(aperture=Aperture(1,"R",1)),
])
def test_malformed_or_over_budget_arcs(changes):
    assert build_copper(top(draws=[replace(ARC, **changes)])).error


def test_approximation_survives_clear_and_blocks_threshold_pass():
    layer = top(draws=[ARC], flashes=[Flash(Point(3,0), PEN)])
    row = gap_row(layer, .8-CHORD_MM/2)
    assert row[0] == "待复核" and row[2] == pytest.approx(.8)
    layer.flashes.append(Flash(Point(0,2), Aperture(2,"R",1), "C"))
    assert build_copper(layer).error
    layer.native_paint_order = bytes([0,1,1])
    index = build_copper(layer)
    assert index.features[0].approximate and Components(index).approximate
    assert index.nearest(XY(0,2))[0] == pytest.approx(.5, abs=.002)
    outline = profile(replace(ARC, start=Point(5,0), end=Point(5,0)))
    row, note = edge_minimum(outline, [("T", index)])
    assert row[0] == pytest.approx(1.9, abs=.005) and "近似" in note


def test_fully_erased_arc_retains_layer_uncertainty():
    layer = top(draws=[ARC], flashes=[
        Flash(Point(0,0), Aperture(12,"R",6), "C"),
        Flash(Point(0,0), PEN), Flash(Point(1,0), PEN)],
        native_paint_order=bytes([0,1,1,1]))
    index = build_copper(layer)
    assert len(index.features) == 2 and Components(index).approximate
    row = gap_row(layer, .7)
    assert row[0] == "待复核" and row[2] == pytest.approx(.8)


def test_sub_tolerance_gap_cannot_merge_and_hide_critical_pair():
    layer = top(flashes=[Flash(Point(x,0), PEN) for x in (0, .2+1e-12, 5)])
    assert gap_row(layer, .1)[0] == "待复核"


def test_even_odd_nesting_and_separate_components():
    region = Region((square(2,8), square(12,14), square(4,6)[::-1], square(0,10)))
    index = build_copper(top(regions=[region]))
    assert len(index.features) == 3
    assert sum(f.core.area for f in index.features) == 72
    assert index.nearest(XY(5,5))[0] == 0
    assert index.nearest(XY(3,5))[0] == 1
    assert Components(index).minimum()[0] == 2


def test_retraced_multisegment_bridge_independent_of_start():
    outer, hole = square(0,10), square(2,8)
    path = outer + (Point(1,1),) + hole + (Point(1,1), outer[0])
    for i in range(len(path)-1):
        region = Region((path[i:] + path[1:i+1],))
        index = build_copper(top(regions=[region]))
        assert index.nearest(XY(5,5))[0] == 3
        assert index.features[0].core.area == 64


@pytest.mark.parametrize("contours", [
    (), (square(0,4)[:-1],), (square(0,4), square(4,6)),
    (square(0,4), square(2,6)), (square(0,4), square(0,4)),
    (points((0,0),(2,2),(0,2),(2,0),(0,0)),),
    (square(0,4) + (Point(1,1), Point(0,0)),),
    (square(0,10) + square(2,8)[2:] + square(2,8)[1:3] + (Point(0,0),),),
])
def test_ambiguous_regions_fail_closed(contours):
    assert build_copper(top(regions=[Region(contours)])).error


def test_bridge_interior_vertex_cannot_touch_another_boundary():
    path = square(0,10) + (Point(1,1),) + square(2,8) + (Point(1,1), Point(0,0))
    third = points((1,1), (1,1.5), (.5,1), (1,1))
    assert build_copper(top(regions=[Region((path, third))])).error


def test_macro_clear_and_region_repaint_order():
    clear = replace(macro(("R", 4, 4, 0, 0, 0)), polarity="C")
    layer = top(regions=[Region((square(5,15),)), Region((square(9,11),))],
                flashes=[clear], native_paint_order=bytes([2,1,2]))
    assert Components(build_copper(layer)).minimum()[0] == 1
    layer.native_paint_order = bytes([2,2,1])
    assert build_copper(layer).nearest(XY(10,10))[0] == 2
    assert build_copper(replace(layer, file_polarity="negative")).error


def profile(*draws):
    return nominal_contours(Board(layers=[Layer("P", "板框", draws=list(draws))]))


def test_profile_duplicates_full_circle_and_distinct_semicircles():
    ring = square(-5,5)
    lines = [Draw(a,b,PEN) for a,b in zip(ring, ring[1:])]
    circle = replace(ARC, end=ARC.start)
    outline = profile(*lines, lines[0], Draw(ring[1],ring[0],PEN),
                      circle, replace(circle, clockwise=True))
    assert len(outline[0]) == 2 and outline[2] == (0,0)
    half = replace(ARC, end=Point(-2,0))
    back = replace(half, start=half.end, end=half.start)
    assert len(profile(half, back, replace(back, clockwise=True))[0]) == 1
    assert profile(half, replace(back, clockwise=True)) is None
    assert profile(circle, replace(circle, polarity="C")) is None
    assert profile(circle, Draw(ARC.start, Point(3,0), PEN)) is None
    assert profile(circle, replace(circle, center=None)) is None


def test_tangent_full_circles_between_sample_points_are_ambiguous():
    a = replace(ARC, start=Point(0,2), end=Point(0,2))
    b = replace(a, start=Point(4,2), end=Point(4,2), center=Point(4,0))
    assert profile(a, b) is None
    separated = replace(b, start=Point(4.1,2), end=Point(4.1,2), center=Point(4.1,0))
    assert len(profile(a, separated)[0]) == 2
