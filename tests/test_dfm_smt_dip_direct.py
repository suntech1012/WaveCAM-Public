from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_smt_dip_direct import smt_dip_review,MEASURED
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN

def fixture(gap=2,unknown=False,clear=False):
    layers=[]
    for face,side,level in (("顶层","top","l1"),("底层","bottom","l2")):
        a=Flash(Point(0,0),Aperture(10,"R",1,1,pad_function="SMDPad"))
        b=Flash(Point(gap,0),Aperture(11,"R",1,1,pad_function="" if unknown else "ComponentPad"))
        f=[a,b]
        if clear:f.append(Flash(Point(10,0),Aperture(12,"C",1),polarity="C"))
        layers.append(Layer(face+"Cu",face+"线路",file_function=("copper",level,side),file_polarity="positive",flashes=f))
    return Board(layers=layers)

def test_explicit_classes_and_separation():
    rows=smt_dip_review(fixture())
    assert [r.status for r in rows]==[MEASURED,PASS,PASS,UNKNOWN]
    assert "1.000000" in rows[1].measured

def test_positive_nominal_overlap_is_not_pass():
    rows=smt_dip_review(fixture(gap=.5))
    assert rows[1].status==rows[2].status==FAIL

def test_contact_guard_remains_unknown():
    rows=smt_dip_review(fixture(gap=1))
    assert rows[1].status==rows[2].status==UNKNOWN

def test_no_inference_from_ordinary_copper():
    rows=smt_dip_review(fixture(unknown=True))
    assert rows[1].status==rows[2].status==UNKNOWN

def test_clear_exposure_disables_source_proof():
    assert all(r.status==UNKNOWN for r in smt_dip_review(fixture(clear=True)))

def test_missing_face_cannot_close_that_face():
    b=fixture();b.layers.pop()
    assert [r.status for r in smt_dip_review(b)]==[MEASURED,PASS,UNKNOWN,UNKNOWN]
