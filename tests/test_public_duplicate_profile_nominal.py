from dataclasses import replace
import math
import pytest
from clearcam.dfm_nominal import nominal_contours, nominal_public_contours
from clearcam.model import Board, Layer, Point, Aperture, Draw, Region, Flash

AP=Aperture(10,"C",.1)
OUTER=[(0,0),(12,0),(12,10),(0,10),(0,.000038)]
INNER=[(5,4),(7,4),(7,6),(5,6),(5,4)]

def draw(points):
    return [Draw(Point(*a),Point(*b),AP) for a,b in zip(points,points[1:])]

def board(region=INNER, *, inner=INNER, outer=OUTER):
    l=Layer("profile","板框",draws=draw(outer)+draw(inner),
            regions=[Region((tuple(Point(*p) for p in region),))],
            file_function=("profile","np"),file_polarity="positive")
    return Board(layers=[l])

@pytest.mark.parametrize("region",[INNER,list(reversed(INNER)),
    INNER[2:-1]+INNER[:3],[(5,4),(6,4),(7,4),(7,6),(5,6),(5,4)]])
def test_exact_duplicate_is_public_nominal_only(region):
    b=board(region); l=b.layers[0]
    original=(list(l.draws),list(l.regions),list(l.warnings),l.native_paint_order)
    assert nominal_contours(b) is None
    result, note=nominal_public_contours(b)
    assert result and len(result[0])==2 and result[2][0]==1
    assert math.isclose(result[2][1],.000038,abs_tol=1e-10)
    assert "完全重合" in note and "原始 CAM 未修改" in note
    assert nominal_contours(b) is None
    assert original==(l.draws,l.regions,l.warnings,l.native_paint_order)

@pytest.mark.parametrize("region",[
    [(5.000001,4),(7.000001,4),(7.000001,6),(5.000001,6),(5.000001,4)],
    [(5,4),(7,4),(7,6),(5,6.000001),(5,4)],
    [(5,4),(7,6),(7,4),(5,6),(5,4)],
    [(5,4),(7,4),(7,6),(5,6)],
    [(5,4),(7,4),(7,4),(7,6),(5,6),(5,4)],
    [(8,7),(9,7),(9,8),(8,8),(8,7)]])
def test_nonidentical_region_never_deduped(region):
    assert nominal_public_contours(board(region))==(None,"")

def test_native_gap_cannot_be_duplicate():
    b=board(inner=INNER[:-1]+[(5,4.000038)])
    assert nominal_contours(replace(b,layers=[replace(b.layers[0],regions=[])]))
    assert nominal_public_contours(b)==(None,"")

@pytest.mark.parametrize("change",[
    {"negative":True}, {"file_function":()}, {"file_polarity":"negative"},
    {"warnings":["unknown"]}, {"native_paint_order":bytes([0])},
    {"regions":[Region((tuple(Point(*p) for p in INNER),),"C")]},
    {"regions":[Region((tuple(Point(*p) for p in INNER),))]*2},
])
def test_invalid_source_metadata_still_blocks(change):
    b=board()
    b.layers=[replace(b.layers[0],**change)]
    assert nominal_public_contours(b)==(None,"")

def test_confirmed_and_preview_recovery_not_overridden():
    a=board(); a.confirmed_dfm_profile=a.layers[0]
    assert nominal_public_contours(a)==(None,"")
    a=board(); a.preview_only_reason="review only"
    assert nominal_public_contours(a)==(None,"")
    a=board(); a.layers.append(board().layers[0])
    assert nominal_public_contours(a)==(None,"")

@pytest.mark.parametrize("module,title",[
  ("clearcam.dfm_copper_gap_limit","同层铜净距"),
  ("clearcam.dfm_mask_bridge","阻焊桥"),
])
def test_missing_optional_geometry_is_review_not_crash(monkeypatch,module,title):
    import sys
    from clearcam import dfm
    monkeypatch.setitem(sys.modules,module,None)
    rows=dfm.analyze(board(),dfm.load_rules())
    evidence=[r for r in rows if r[1]==title and "专项几何组件不可用" in r[8]]
    assert len(evidence)==1
    assert evidence[0][0]=="待复核" and evidence[0][2] is None and evidence[0][3] is None
