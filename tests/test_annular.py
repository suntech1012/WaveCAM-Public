"""Annular ring geometry and fabrication provenance regressions."""
from dataclasses import replace
from math import hypot,pi,cos,sin,radians
import pytest

from clearcam.annular import _hole_shape,_pad_shape,_signed_rim,measure_annular_ring
from clearcam.excellon import parse_excellon_text
from clearcam.gerber import GerberParser
from clearcam.measure import board_holes
from clearcam.model import Aperture,Board,Draw,Flash,Layer,Point,Region

ORIGIN=Point(0.,0.)
DRILL=Aperture(1,'C',.5)
PAD=Aperture(10,'C',2.)
TOP='顶层线路'
BOT='底层线路'
INNER='内层线路'


def fixture(*,hit=Flash(ORIGIN,DRILL),pad=Flash(ORIGIN,PAD),depth='through',span=(1,2),plated=True,side=TOP,level=1):
    drill=Layer('holes.drl','钻孔',flashes=[hit] if isinstance(hit,Flash) else [],
                draws=[hit] if isinstance(hit,Draw) else [],
                drill_plated=plated,drill_depth=depth,drill_span=span)
    copper=Layer('signal.gbr',side,flashes=[pad] if pad else [],copper_level=level)
    board=Board(layers=[drill,copper])
    hole=next(iter(board_holes(board)))
    return board,hole,copper


def near_point(a,b):
    return (a.x,a.y)==pytest.approx((b.x,b.y),abs=1e-9)


def assert_witness(result,hole,pad):
    assert result.a is not None and result.b is not None
    assert abs(_signed_rim(result.a,_hole_shape(hole))[0])<1e-8
    assert abs(_signed_rim(result.b,_pad_shape(pad))[0])<1e-8
    if result.status=='ok':
        assert hypot(result.a.x-result.b.x,result.a.y-result.b.y)==pytest.approx(result.distance,abs=1e-9)


def test_concentric_and_eccentric_ring_measure_original_pad_not_joined_trace():
    for xy in (ORIGIN,Point(.175,-.225)):
        b,h,c=fixture(hit=Flash(xy,DRILL))
        c.draws.append(Draw(ORIGIN,Point(3.,0.),Aperture(99,'C',.8)))
        result=measure_annular_ring(b,h,c)
        assert result.status=='ok'
        assert result.distance==pytest.approx(.75-hypot(xy.x,xy.y),abs=1e-9)
        assert_witness(result,h,c.flashes[0])


def test_rotated_offset_rectangle_uses_nearest_original_side():
    a=radians(37.)
    def at(x,y):return Point(x*cos(a)-y*sin(a),x*sin(a)+y*cos(a))
    hit=Flash(at(.33,.20),Aperture(1,'C',.40))
    p=Flash(ORIGIN,Aperture(10,'R',2.2,1.2,rotation=37.))
    b,h,c=fixture(hit=hit,pad=p)
    result=measure_annular_ring(b,h,c)
    assert result.status=='ok'
    assert result.distance==pytest.approx(.20,abs=1e-9)
    assert near_point(result.a,at(.33,.40)) and near_point(result.b,at(.33,.60))
    assert_witness(result,h,p)


def test_offset_obround_flash_uses_exact_rounded_cap():
    p=Flash(ORIGIN,Aperture(10,'O',3.,1.))
    b,h,c=fixture(hit=Flash(Point(1.2,.1),Aperture(1,'C',.25)),pad=p)
    result=measure_annular_ring(b,h,c)
    assert result.status=='ok'
    assert result.distance==pytest.approx(.5-hypot(.2,.1)-.125,abs=1e-9)
    assert_witness(result,h,p)


def test_convex_explicit_polygon_flash_uses_original_vertices():
    polygon=((-1.,-1.),(1.,-1.),(1.,.5),(.5,1.),(-1.,1.),(-1.,-1.))
    p=Flash(ORIGIN,Aperture(10,'MACRO',3.,macro_geometry=(('P',polygon,0.),)))
    b,h,c=fixture(hit=Flash(Point(.6,.6),Aperture(1,'C',.35)),pad=p)
    result=measure_annular_ring(b,h,c)
    assert result.status=='ok'
    assert result.distance==pytest.approx(.30/2**.5-.175,abs=1e-9)
    assert_witness(result,h,p)


def test_slot_uses_axis_end_not_slot_midpoint():
    hit=Draw(Point(-.4,.15),Point(.5,.15),Aperture(1,'C',.4))
    b,h,c=fixture(hit=hit)
    assert h.shape=='slot'
    result=measure_annular_ring(b,h,c)
    assert result.status=='ok'
    assert result.distance==pytest.approx(.8-hypot(.5,.15),abs=1e-9)
    assert_witness(result,h,c.flashes[0])


@pytest.mark.parametrize('p,hit', [
    (Flash(ORIGIN,PAD),Flash(Point(.8,0.),DRILL)),
    (Flash(ORIGIN,PAD),Flash(Point(.75,0.),DRILL)),
    (Flash(ORIGIN,Aperture(10,'R',2.,2.)),Flash(Point(.8,.5),DRILL)),
    (Flash(ORIGIN,Aperture(10,'O',3.,1.)),Flash(Point(1.35,.10),DRILL)),
    (Flash(ORIGIN,Aperture(10,'R',2.,2.)),Draw(Point(-1.5,.0),Point(.9,.0),DRILL)),
])
def test_breakout_or_tangency_reports_zero_and_original_intersection(p,hit):
    b,h,c=fixture(hit=hit,pad=p)
    result=measure_annular_ring(b,h,c)
    assert result.status=='breakout'
    assert result.distance==0.
    assert near_point(result.a,result.b)
    assert_witness(result,h,p)


def test_a_bore_can_cover_pad_without_intersection():
    b,h,c=fixture(hit=Flash(ORIGIN,Aperture(1,'C',2.5)))
    result=measure_annular_ring(b,h,c)
    assert result.status=='breakout'
    assert result.distance==0.
    assert_witness(result,h,c.flashes[0])


@pytest.mark.parametrize('kwargs',[
    dict(plated=False),dict(plated=None),dict(depth='blind'),dict(depth='buried'),
    dict(depth=''),dict(span=None),dict(span=(2,2)),dict(level=2),
    dict(side=INNER,level=None,span=(1,4)),dict(side=INNER,level=4,span=(1,4)),
    dict(side=BOT,level=3,span=(1,4)),
])
def test_unverified_metal_or_layer_span_never_guessed(kwargs):
    b,h,c=fixture(**kwargs)
    r=measure_annular_ring(b,h,c)
    assert r.status=='unsupported' and r.distance is None and r.a is None and r.b is None


def test_inner_copper_at_a_verified_layer_and_inconsistent_bottom_stack():
    b,h,c=fixture(side=INNER,level=2,span=(1,4))
    b.layers.append(Layer('bottom.gbl',BOT,copper_level=4))
    assert measure_annular_ring(b,h,c).distance==pytest.approx(.75)
    b.layers[-1].copper_level=3
    assert measure_annular_ring(b,h,c).status=='unsupported'


def test_missing_duplicate_or_unsupported_pad_not_inferred_from_other_copper():
    b,h,c=fixture()
    f=c.flashes[0]
    c.flashes.append(replace(f,aperture=replace(PAD,code=99)))  # same flash, same position
    assert measure_annular_ring(b,h,c).status=='ok'
    c.flashes.append(replace(f,aperture=replace(PAD,size_x=3.)))
    assert measure_annular_ring(b,h,c).status=='unsupported'
    c.flashes[:]=[replace(f,aperture=replace(PAD,shape='MACRO',macro_parameters=(1.,)))]
    assert measure_annular_ring(b,h,c).status=='unsupported'
    c.flashes.clear()
    c.draws.append(Draw(ORIGIN,Point(3.,0.),Aperture(99,'C',.8)))
    assert measure_annular_ring(b,h,c).status=='unsupported'


def test_nearby_non_matching_pad_is_not_inferred_to_explain_breakout():
    b,h,c=fixture(pad=Flash(Point(1.1,0.),PAD))
    assert measure_annular_ring(b,h,c).status=='unsupported'


def test_mixed_or_duplicate_drill_at_same_xy_requires_review():
    b,h,c=fixture()
    b.layers.append(replace(b.layers[0],name='npth.drl',drill_plated=False))
    assert measure_annular_ring(b,h,c).status=='unsupported'
    b.layers.pop()
    b.layers[0].flashes.append(Flash(ORIGIN,replace(DRILL,size_x=.7)))
    assert measure_annular_ring(b,h,c).status=='unsupported'


def test_local_clear_before_verified_last_flash_repaints_but_afterwards_requires_review():
    b,h,c=fixture()
    c.regions.append(Region(((Point(.6,-.4),Point(1.15,-.4),Point(1.15,.4),Point(.6,.4)),),'C'))
    c.native_paint_order=b'\x02\x01'
    assert measure_annular_ring(b,h,c).status=='ok'
    c.native_paint_order=b'\x01\x02'
    assert measure_annular_ring(b,h,c).status=='unsupported'
    c.native_paint_order=None
    assert measure_annular_ring(b,h,c).status=='unsupported'
    c.regions[0]=replace(c.regions[0],contours=((Point(4.,0.),Point(5.,0.),Point(5.,1.),Point(4.,1.)),))
    assert measure_annular_ring(b,h,c).status=='ok'


def test_native_xnc_and_gerber_select_through_ring_with_no_ui_geometry():
    drill=parse_excellon_text("M48\n;#@! TF.FileFunction,Plated,1,2,PTH\nMETRIC,TZ\nT01C0.50\n%\nT01\nX1.100Y2.000\nM30\n")
    copper=GerberParser().parse("%FSLAX46Y46*%%MOMM*%%TF.FileFunction,Copper,L1,Top*%"
                              "%ADD10C,2.0*%D10*X1000000Y2000000D03*M02*","top.gtl")
    b=Board(layers=[drill,copper])
    h,=board_holes(b)
    r=measure_annular_ring(b,h,copper)
    assert r.status=='ok' and r.distance==pytest.approx(.65)

