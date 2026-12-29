from clearcam.model import Board,Layer,Flash,Draw,Point,Aperture
from clearcam.dfm_ict_direct import ict_review,MEASURED
from clearcam.dfm_direct_geometry import PASS,FAIL,UNKNOWN
LIM={"source":"Synthetic test limits only","values":{"ict_pitch_mm":2,"ict_edge_mm":1}}
def fixture(*,pitch=3,mask=True,marked=True,offset=0,profile=True,repeat=False):
    a=Aperture(1,"C",.6,pad_function="TestPad" if marked else "")
    pts=[Point(4,4),Point(4+pitch,4)]
    cu=[Flash(v,a) for v in pts]
    if repeat:cu.append(cu[0])
    layers=[Layer("Cu","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",flashes=cu)]
    if mask:
        ma=Aperture(2,"C",1)
        layers.append(Layer("mask","顶层阻焊",file_function=("soldermask","top"),file_polarity="negative",flashes=[Flash(Point(v.x+offset,v.y),ma) for v in pts]))
    if profile:
        corners=[Point(0,0),Point(20,0),Point(20,20),Point(0,20)]
        layers.append(Layer("profile","板框",file_function=("profile","np"),file_polarity="positive",draws=[Draw(x,y,Aperture(3,"C",.01)) for x,y in zip(corners,corners[1:]+corners[:1])]))
    return Board(layers=layers,reported_job={"revision":"R1"})
def test_explicit_geometry():
    rows=ict_review(fixture(),LIM)
    assert [x.status for x in rows]==[MEASURED,PASS,MEASURED,PASS,PASS,UNKNOWN]
    assert "0.600000" in rows[2].measured and "3.000000" in rows[3].measured
def test_pitch_and_exposure_independent():
    rows=ict_review(fixture(pitch=1,offset=8),LIM)
    assert rows[1].status==rows[3].status==FAIL
def test_missing_profile_and_limits():
    rows=ict_review(fixture(profile=False),{})
    assert rows[3].status==MEASURED and rows[4].status==UNKNOWN
def test_no_guessed_testpoint_identity():
    assert all(v.status==UNKNOWN for v in ict_review(fixture(marked=False),LIM))
def test_duplicate_and_stale():
    assert all(v.status==UNKNOWN for v in ict_review(fixture(repeat=True),LIM))
    assert all(v.status==UNKNOWN for v in ict_review(fixture(),LIM,evidence={"board_revision":"R2"}))
def test_mask_missing_and_tolerance():
    rows=ict_review(fixture(mask=False,pitch=2),LIM)
    assert rows[1].status==UNKNOWN and rows[3].status==UNKNOWN
