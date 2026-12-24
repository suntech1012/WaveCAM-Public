"""Regression coverage for source roles and physical drill depth."""
import pytest
from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QColor

from clearcam.excellon import parse_excellon_text
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Draw, Layer, Point
from clearcam.panelize import write_excellon
from clearcam.render import LayerRenderer
from clearcam.simulate import (SIM_BLIND_RECESS, board_path, closed_loop_points,
                               compose_image, material_bounds)


def parsed(role, payload="X020000Y040000D03*", filename="misleading-Top-Mask.gbr"):
    return GerberParser().parse(
        f"%TF.FileFunction,{role}*%%FSLAX24Y24*%%MOMM*%%ADD10C,0.8*%D10*"
        + payload + "M02*", filename)


@pytest.mark.parametrize(("role","kind","level"), [
    ("Copper,L1,Top","顶层线路",1),
    ("Copper,L8,Bot","底层线路",8),
    ("Copper,L7,Inr,Plane","内层线路",7),
    ("Legend,Bot","底层丝印",None),
    ("Paste,Bot","底层钢网",None),
    ("Soldermask,Bot","底层阻焊",None),
    ("Profile,NP","板框",None),
    ("Component,L1,Top","其他",None),
])
def test_file_function_overrides_filename(role,kind,level):
    layer = parsed(role)
    assert (layer.kind,layer.copper_level) == (kind,level)


def profile():
    a = Aperture(10,"C",.1)
    q = [Point(0,0),Point(12,0),Point(12,9),Point(0,9)]
    return Layer("outline.gko","板框",draws=[Draw(i,j,a) for i,j in zip(q,q[1:]+q[:1])])


def test_drill_depth_and_routes(tmp_path):
    through = parsed("NonPlated,1,8,NPTH,Rout","X020000Y040000D02*X040000Y040000D01*")
    blind_top = parsed("Plated,2,1,Blind,Drill","X060000Y040000D03*")
    blind_bottom = parsed("Plated,8,7,Blind,Drill","X080000Y040000D03*")
    buried = parsed("Plated,2,7,Buried,Drill","X100000Y040000D03*")
    bottom = parsed("Copper,L8,Bot")
    layers = [profile(),bottom,through,blind_top,blind_bottom,buried]
    for side in ("top","bottom"):
        image = compose_image(Board(layers=layers),LayerRenderer(),QSize(250,190),20,
                              QPointF(0,180),side=side,mirrored=False,cache_layers=False)
        assert image.pixelColor(60,100).alpha() == 0
        assert image.pixelColor(200,100).alpha() == 255
        entry, opposite = (120,160) if side == "top" else (160,120)
        assert image.pixelColor(entry,100) == QColor(SIM_BLIND_RECESS)
        assert image.pixelColor(opposite,100) != QColor(SIM_BLIND_RECESS)
        assert image.pixelColor(opposite,100).alpha() == 255
    assert through.drill_plated is False and blind_top.drill_span == (1,2)
    with pytest.raises(ValueError,match="跨度"):
        write_excellon(buried,tmp_path/"test.drl")
    write_excellon(through,tmp_path/"through.drl")
    assert ";TYPE=NON_PLATED" in (tmp_path/"through.drl").read_text()


def test_xnc_and_legacy_fallback():
    xnc = parse_excellon_text("M48\n;#@! TF.FileFunction,Plated,2,7,Buried,Drill\n"
                             "METRIC,TZ\nT01C0.30\n%\nT01\nX5.0Y6.0\nM30\n")
    assert xnc.drill_depth == "buried" and xnc.drill_span == (2,7)
    assert len(xnc.flashes) == 1
    legacy = GerberParser().parse("%FSLAX24Y24*%%MOMM*%M02*","bottom.gbl")
    assert legacy.kind == "底层线路" and not legacy.file_function


def test_sub_two_micron_profile_and_duplicate_slot():
    layer = profile()
    p = layer.draws[0]
    layer.draws[0] = Draw(p.start,Point(p.end.x+.00124,p.end.y),p.aperture)
    slot = [Point(2,2),Point(4,2),Point(4,4),Point(2,4)]
    for dx in (0,.0008):
        this = [Point(p.x+dx,p.y) for p in slot]
        layer.draws += [Draw(a,b,p.aperture) for a,b in zip(this,this[1:]+this[:1])]
    board = Board(layers=[layer])
    assert len(closed_loop_points(layer)) == 2
    material = board_path(board,QPointF)
    assert material.contains(QPointF(6,5))
    assert not material.contains(QPointF(3,3))
    assert material_bounds(board).width == pytest.approx(12,abs=.002)


def test_real_open_gap_is_not_closed():
    layer = profile()
    p = layer.draws[0]
    layer.draws[0] = Draw(p.start,Point(p.end.x-.08,p.end.y),p.aperture)
    assert not closed_loop_points(layer)
