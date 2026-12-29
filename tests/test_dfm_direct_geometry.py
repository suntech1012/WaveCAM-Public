import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_direct_geometry import direct_review,PASS,FAIL,UNKNOWN

def fixture(*,paste_x=0,mask_x=0,hole_x=4,second_hole_x=6,paste_role=True):
    def flash(x,a):return Flash(Point(x,0),a)
    cu=Layer("cu","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",flashes=[flash(0,Aperture(1,"R",2,2))])
    ma=Layer("mask","顶层阻焊",file_function=("soldermask","top"),file_polarity="negative",flashes=[flash(mask_x,Aperture(2,"R",2.2,2.2))])
    pa=Layer("paste","顶层钢网",file_function=("paste","top") if paste_role else (),file_polarity="positive",flashes=[flash(paste_x,Aperture(3,"R",1,1))])
    drill=Layer("drill","钻孔",drill_depth="through",drill_span=(1,2),drill_plated=True,flashes=[flash(hole_x,Aperture(4,"C",.6)),flash(second_hole_x,Aperture(4,"C",.6))])
    b=Board(layers=[cu,ma,pa,drill]);b.explicit_empty_paste["bottom"]="declared empty fixture";return b

def test_independent_nominal_checks_pass():
    rows=direct_review(fixture());assert [r.status for r in rows]==[PASS,PASS,PASS,UNKNOWN]
    assert "1.400000" in rows[0].measured and "1/1" in rows[1].measured

def test_no_exposed_pad_is_geometric_anomaly():
    rows=direct_review(fixture(mask_x=8));assert rows[1].status==FAIL

def test_paste_to_drill_overlap_only_geometry():
    rows=direct_review(fixture(hole_x=0));assert rows[2].status==FAIL and "通孔回流" in rows[2].detail

def test_drill_overlap_not_pass():
    rows=direct_review(fixture(second_hole_x=4.1));assert rows[0].status==FAIL and rows[2].status==UNKNOWN

def test_unverified_or_missing_face_never_passes():
    b=fixture(paste_role=False);assert [r.status for r in direct_review(b)][1:3]==[UNKNOWN,UNKNOWN]
    b=fixture();b.explicit_empty_paste.clear();assert [r.status for r in direct_review(b)][1:3]==[UNKNOWN,UNKNOWN]

def test_unverified_drill_never_passes():
    b=fixture();b.layers[-1].drill_depth="unknown";assert direct_review(b)[2].status==UNKNOWN
