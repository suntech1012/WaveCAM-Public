from dataclasses import replace
import math
import pytest
from clearcam import copper,dfm
from clearcam.model import Aperture,Board,Draw,Flash,Layer,Point
from clearcam.parameter_macro import certify_parameter_macro
from clearcam.panel_keepout import _ROUND
from clearcam.dfm_nominal import nominal_contours,copper_edge_measurement

def aperture():
    args=(.25,-.6,-.35,.6,-.35,.6,.35,-.6,.35,0.)
    records,atoms,bound=certify_parameter_macro("round*"+ "*".join(_ROUND)+"*",args)
    return Aperture(21,"MACRO",1.7,1.2,macro_name="not-a-proof",
        macro_parameters=args,macro_geometry=atoms,macro_records=records,keepout_radius=bound)

def layer(ap=None, *, polarity="D",center=Point(2,4)):
    return Layer("top","顶层线路",flashes=[Flash(center,ap or aperture(),polarity=polarity)],
                 file_polarity="positive")

def board(l):
    corners=[(0,0),(12,0),(12,10),(0,10),(0,0)]
    frame=Layer("profile","板框",draws=[Draw(Point(*a),Point(*b),Aperture(1,"C",.1)) for a,b in zip(corners,corners[1:])],
                file_function=("profile","np"),file_polarity="positive")
    return Board(layers=[frame,l])

@pytest.mark.parametrize("angle",[0,90,180,270,37])
def test_exact_core_matches_existing_primitive_union(angle):
    ap=replace(aperture(),rotation=angle); l=layer(ap)
    assert copper.build_copper(l).error
    idx=copper.build_copper(l,nominal_certified_macros=True)
    assert not idx.error and idx.nominal_roundrects==1 and len(idx.features)==1
    f=idx.features[0]; reference=copper._macro(l.flashes[0])
    assert f.radius==.25 and f.flash is l.flashes[0]
    assert f.surface().hausdorff_distance(reference.surface()) <= 2*copper.CHORD_MM+1e-9

@pytest.mark.parametrize("changes",[
    {"macro_records":("fake",)},{"macro_geometry":()},{"keepout_radius":.1},
    {"macro_parameters":(.5,0,0,1,0,1,1,0,1,0)},
    {"macro_name":None},{"hole":.05},{"size_x":0},{"rotation":float("nan")},
])
def test_parameter_tampering_remains_pending(changes):
    assert copper.build_copper(layer(replace(aperture(),**changes)),nominal_certified_macros=True).error

def test_clear_or_other_unsupported_objects_remain_blocked():
    assert copper.build_copper(layer(polarity="C"),nominal_certified_macros=True).error
    l=layer();l.flashes.append(Flash(Point(3,4),replace(aperture(),macro_records=("fake",))))
    assert copper.build_copper(l,nominal_certified_macros=True).error

def test_public_nominal_fallback_does_not_poison_strict_cache():
    l=layer();b=board(l);outline=nominal_contours(b)
    strict=copper.build_copper(l);cache={id(l):strict}; assert strict.error
    before,reason=copper_edge_measurement(outline,[l],cache)
    assert before is None
    after,coverage=copper_edge_measurement(outline,[l],cache,nominal_certified_macros=True)
    assert cache[id(l)] is strict and strict.error
    assert math.isclose(after[0],1.15,abs_tol=1e-10)
    assert "核验 1 个圆角矩形参数宏" in coverage
    result=[r for r in dfm.analyze(b,dfm.load_rules()) if r[1]=="铜到板框" and r[2] is not None]
    assert len(result)==1 and result[0][0]=="未配置"
    assert math.isclose(result[0][2],1.15,abs_tol=1e-10)
    assert "仅用于名义测量" in result[0][8]
    company=dict(source="synthetic",version="1",rules={"copper_edge":dict(enabled=True,min_mm=.1,clause="test")})
    assert all(r[2] is None and r[0]=="待复核" for r in dfm.analyze(b,company) if r[1]=="铜到板框")

def outline_aperture():
    # Explicitly repeated closing point: no area or orientation change.
    raw="4,1,5,-0.4,-0.2,0.4,-0.2,0.4,0.2,-0.4,0.2,-0.4,-0.2,-0.4,-0.2,$1"
    args=(37.,)
    records,atoms,bound=certify_parameter_macro("outline*"+raw+"*",args)
    return Aperture(23,"MACRO",.8,.4,macro_name="not-a-proof",
        macro_records=records,macro_parameters=args,macro_geometry=atoms,keepout_radius=bound)

@pytest.mark.parametrize("angle",[0,90,180,270,37])
def test_exact_rotated_outline_with_duplicate_closing_point(angle):
    from shapely.geometry import Polygon
    ap=replace(outline_aperture(),rotation=angle)
    l=layer(ap)
    assert copper.build_copper(l).error
    idx=copper.build_copper(l,nominal_certified_macros=True)
    assert not idx.error and idx.nominal_outlines==1 and idx.nominal_roundrects==0
    f=idx.features[0]
    theta=math.radians(37.+angle)
    c,s=math.cos(theta),math.sin(theta)
    raw=ap.macro_geometry[0][1]
    expected=Polygon([(2+c*x-s*y,4+s*x+c*y) for x,y in raw])
    assert f.radius==0 and expected.is_valid and f.core.hausdorff_distance(expected)<=1e-9
    assert math.isclose(f.core.area,.32,abs_tol=1e-9)

@pytest.mark.parametrize("change",[
    {"macro_records":("4,0,5,0,0,1,0,1,1,0,1,0,0,0,0,$1",)},
    {"macro_geometry":()}, {"macro_parameters":(90.,)}, {"keepout_radius":.025},
    {"hole":.05},
])
def test_outline_tampering_remains_pending(change):
    assert copper.build_copper(layer(replace(outline_aperture(),**change)),nominal_certified_macros=True).error

def test_mixed_certified_kinds_have_separate_public_evidence():
    l=layer()
    l.flashes.append(Flash(Point(3,5),outline_aperture()))
    b=board(l);outline=nominal_contours(b)
    strict=copper.build_copper(l);cache={id(l):strict}
    assert strict.error
    row,note=copper_edge_measurement(outline,[l],cache,nominal_certified_macros=True)
    assert row and row[3]==2 and cache[id(l)] is strict
    assert "1 个圆角矩形参数宏" in note and "1 个旋转轮廓参数宏" in note
    assert copper.build_copper(layer(outline_aperture(),polarity="C"),nominal_certified_macros=True).error
