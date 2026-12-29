from unittest.mock import patch
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_stencil_direct import stencil_review,MEASURED
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN,NA
def fixture(*,gap=2,role=True,circle=False):
    layers=[]
    for side,name in (("top","顶层"),("bottom","底层")):
        a=Aperture(1,"C" if circle else "R",1,1)
        layers.append(Layer(name+"paste",name+"钢网",file_function=("paste",side) if role else (),file_polarity="positive",flashes=[Flash(Point(0,0),a),Flash(Point(gap,0),a)]))
    return Board(layers=layers)
def params(**kw):
    return dict(board_key="boardkey",source="Synthetic engineering limits",confirmed=True,uniform=True,thickness_mm=.1,area_ratio_min=.66,web_min_mm=.2,**kw)
def run(b,info=None):
    with patch("clearcam.dfm_stencil_direct.fingerprint",return_value="boardkey"):
        return stencil_review(b,info)
def test_no_limit_reports_only_measurement():
    r=run(fixture());assert [a.status for a in r]==[MEASURED]*4 and "0.250000" in r[0].measured
def test_exact_rectangle_and_circle_pass():
    for b in (fixture(),fixture(circle=True)):
        r=run(b,params());assert [a.status for a in r]==[PASS]*4 and "2.500000" in r[0].measured
def test_approved_limit_fail_and_independent_web():
    q=params();q["area_ratio_min"]=3
    r=run(fixture(gap=1.1),q)
    assert [a.status for a in r]==[FAIL]*4
def test_web_boundary_remains_unknown():
    r=run(fixture(gap=1.2),params());assert r[0].status==PASS and r[1].status==UNKNOWN
def test_wrong_source_and_untrusted_layer():
    q=params();q["board_key"]="wrong"
    assert all(a.status==MEASURED for a in run(fixture(),q))
    assert all(a.status==UNKNOWN for a in run(fixture(role=False),params()))
def test_explicit_empty_face():
    b=fixture();b.layers.pop();b.explicit_empty_paste["bottom"]="source-empty"
    assert [a.status for a in run(b,params())]==[PASS,PASS,NA,NA]
