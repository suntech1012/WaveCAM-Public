"""Synthetic millimetre geometry only."""
import math
import random
from dataclasses import replace

import pytest
from shapely import Point as XY, LineString

from clearcam import dfm
from clearcam.copper import build_copper
from clearcam.dfm_nominal import nominal_contours, nominal_edge_rows
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point, Region

ROUND = Aperture(10, "C", 1)
PAD = Flash(Point(2, 3), ROUND)
TRACE = Draw(Point(1, 3), Point(8, 3), ROUND)
HEADER = "%FSLAX36Y36*%%MOMM*%%ADD10C,1*%D10*G01*"


def copper(**kwargs):
    return Layer("top", "顶层线路", **kwargs)


def frame():
    pts = [Point(x, y) for x, y in [(0,0), (10,0), (10,10), (0,10), (0,0)]]
    return Layer("frame", "板框", file_function=("profile",),
                 draws=[Draw(a, b, ROUND) for a, b in zip(pts, pts[1:])])


def analyze(*layers):
    return [r for r in dfm.analyze(Board(layers=[frame(), *layers]), dfm.load_rules())
            if r[1] == "铜到板框"]


def test_gerber_repaint_through_public_entry():
    text = HEADER + (
        "X1000000Y3000000D02*X8000000Y3000000D01*"
        "%LPC*%G36*X0Y1000000D02*X4000000Y1000000D01*"
        "X4000000Y5000000D01*X0Y5000000D01*X0Y1000000D01*G37*"
        "%LPD*%X2000000Y3000000D03*M02*")
    layer = GerberParser().parse(text, "top.gtl")
    index = build_copper(layer)
    assert layer.native_paint_order == bytes([0, 2, 1])
    assert index.nearest(XY(1, 3))[0] == pytest.approx(.5)
    assert index.nearest(XY(2, 3))[0] == 0
    assert index.nearest(XY(3.5, 3))[0] == pytest.approx(.5)
    row, = [r for r in analyze(layer) if r[2] is not None]
    assert row[:4] == ("未配置", "铜到板框", 1.5, None)
    assert "近似" in row[8]


def test_erased_is_empty_and_independent_of_other_layers():
    erased = copper(flashes=[PAD, replace(PAD, polarity="C")])
    index = build_copper(erased)
    assert not index.error and index.nearest(XY(2, 3)) is None
    assert analyze(erased)[-1][0] == "待复核"
    assert analyze(erased, copper(draws=[TRACE]))[-1][2] == pytest.approx(.5)


def test_repeated_clear_and_repaint_same_type():
    mask = replace(PAD, aperture=Aperture(11, "R", 1, 1), polarity="C")
    base = replace(PAD, aperture=Aperture(12, "R", 3, 3))
    index = build_copper(copper(flashes=[base, mask, PAD, mask]))
    assert index.nearest(XY(2, 3))[0] == pytest.approx(.5)
    assert index.nearest(XY(1, 3))[0] == 0


@pytest.mark.parametrize("ap,gap", [
    (Aperture(1, "R", 2, 1, rotation=45), 2-1.5/math.sqrt(2)),
    (Aperture(2, "O", 1, 3, rotation=45), 1.5-1/math.sqrt(2)),
    (ROUND, 1.5),
])
def test_shape_clearance(ap, gap):
    layer = copper(flashes=[replace(PAD, aperture=ap)])
    profile = nominal_contours(Board(layers=[frame()]))
    assert nominal_edge_rows(profile, [], [layer], "copper")[0] == pytest.approx(gap)
    assert build_copper(layer).nearest(LineString([(0,0), (0,10)]))[0] == pytest.approx(gap)


@pytest.mark.parametrize("layer", [
    copper(negative=True, flashes=[PAD]),
    copper(warnings=["loss"], flashes=[PAD]),
    copper(draws=[TRACE], flashes=[replace(PAD, polarity="C")]),
    copper(draws=[TRACE], native_paint_order=b"\x01"),
    copper(flashes=[replace(PAD, polarity="?")]),
    copper(flashes=[replace(PAD, aperture=replace(ROUND, hole=.1))]),
    copper(flashes=[replace(PAD, aperture=replace(ROUND, macro_name="unknown"))]),
    copper(flashes=[replace(PAD, aperture=replace(ROUND, shape="P"))]),
    copper(flashes=[replace(PAD, center=Point(math.nan, 2))]),
    copper(draws=[replace(TRACE, arc=True, center=Point(4.5, 3))]),
    copper(regions=[Region(((Point(0,0), Point(1,0), Point(0,1)),))]),
    copper(regions=[Region(((Point(0,0), Point(1,1), Point(1,0), Point(0,1), Point(0,0)),))]),
])
def test_incomplete_cannot_hide_behind_other_layer(layer):
    index = build_copper(layer)
    assert index.error and not index.features
    with pytest.raises(ValueError):
        index.nearest(XY(1, 1))
    rows = analyze(copper(draws=[TRACE]), layer)
    assert rows[-1][0] == "待复核" and all(r[2] is None for r in rows)


def test_lossy_region_arc_is_flagged():
    layer = GerberParser().parse(HEADER + "G36*X0Y0D02*G03X2000000Y0I1000000J0D01*G01X0Y0D01*G37*M02*")
    assert layer.warnings and build_copper(layer).error


def test_nearest_refines_beyond_nearest_axis():
    wide = Flash(Point(5, 0), Aperture(11, "C", 9))
    small = Flash(Point(1, 0), Aperture(12, "C", .1))
    index = build_copper(copper(flashes=[small, wide]))
    gap, feature = index.nearest(XY(0, 0))
    assert gap == .5 and feature.point == wide.center


def test_index_matches_exhaustive():
    rng = random.Random(1729)
    pads = [Flash(Point(rng.uniform(-20,20), rng.uniform(-20,20)),
                  Aperture(10, rng.choice(["R","O"]), rng.random()+.1, 2, rotation=i))
            for i in range(250)]
    index = build_copper(copper(flashes=pads, draws=[TRACE]))
    for _ in range(60):
        p = XY(rng.uniform(-20,20), rng.uniform(-20,20))
        assert index.nearest(p)[0] == pytest.approx(min(f.distance(p) for f in index.features))


def test_scan_above_old_budget_keeps_trace():
    layer = copper(flashes=[PAD]*1700, draws=[TRACE])
    loop = [(i/40, 0) for i in range(401)] + [(10,10), (0,10), (0,0)]
    profile = [loop], list(zip(loop, loop[1:])), (0, 0.)
    row = nominal_edge_rows(profile, [], [layer], "copper")
    assert row[0] == .5 and row[3] == 1701
