from clearcam.model import Board,Layer,Flash,Draw,Point,Aperture
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN
from clearcam.dfm_mark_direct import mark_review

LIMITS={"thresholds":{"fid_d":1,"fid_window":3,"fid_edge":3.5,"fid_min":2,"fid_max":3}}

def fixture(*,marked=True,diameter=1,opening=3,x=4,outline=True,mask=True,duplicate=False):
    points=[Point(x,4),Point(16,16)]
    a=Aperture(10,"C",diameter,pad_function="FiducialPad" if marked else "")
    m=Aperture(11,"C",opening)
    layers=[]
    for side,face,level in (("top","顶层","l1"),("bottom","底层","l2")):
        ls=[Flash(pt,a) for pt in points]
        if duplicate:ls.append(ls[0])
        layers.append(Layer(face+"Cu",face+"线路",file_function=("copper",level,side),file_polarity="positive",flashes=ls))
        if mask:layers.append(Layer(face+"Mask",face+"阻焊",file_function=("soldermask",side),file_polarity="negative",flashes=[Flash(pt,m) for pt in points]))
    if outline:
        corners=[Point(0,0),Point(20,0),Point(20,20),Point(0,20)]
        layers.append(Layer("profile","板框",file_function=("profile","np"),file_polarity="positive",draws=[Draw(p,q,Aperture(12,"C",.01)) for p,q in zip(corners,corners[1:]+corners[:1])]))
    b=Board(layers=layers,reported_job={"revision":"R1"})
    e={"board_revision":"R1","coverage":{"fiducials":True},"fiducials":[{"side":s,"xy":[p.x,p.y],"scope":"global"} for s in ("top","bottom") for p in points]}
    return b,e

def states(b,e=None,t=LIMITS):return [r.status for r in mark_review(b,t,e)]

def test_x2_known_marks_geometry_not_complete_inventory():
    b,e=fixture()
    assert states(b)==[PASS,UNKNOWN,PASS,PASS,PASS,UNKNOWN]
    assert states(b,e)==[PASS,PASS,PASS,PASS,PASS,UNKNOWN]

def test_legacy_candidate_no_identity_never_false_pass():
    b,e=fixture(marked=False)
    assert states(b)==[UNKNOWN]*6
    assert states(b,e)==[PASS,PASS,PASS,PASS,PASS,UNKNOWN]

def test_undersize_window_and_edge_are_independent():
    b,e=fixture(opening=2,x=3)
    assert states(b,e)==[PASS,PASS,PASS,FAIL,FAIL,UNKNOWN]

def test_unconfigured_or_modified_evidence_stays_open():
    b,e=fixture(diameter=1.02,mask=False,outline=False)
    assert states(b,e)==[PASS,PASS,UNKNOWN,UNKNOWN,UNKNOWN,UNKNOWN]
    assert states(b,e,t={})==[PASS,UNKNOWN,UNKNOWN,UNKNOWN,UNKNOWN,UNKNOWN]
    assert states(b,dict(e,board_revision="R2"))==[UNKNOWN]*6

def test_duplicate_marks_do_not_count():
    b,e=fixture(duplicate=True)
    assert states(b,e)==[UNKNOWN]*6
