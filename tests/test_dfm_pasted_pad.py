from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_pasted_pad import inspect
from clearcam.dfm_direct_geometry import direct_review,PASS,FAIL,UNKNOWN
def fixture(tmp_path,hole=3):
    a=Aperture(1,"R",2,2);p=Aperture(2,"R",1,1);d=Aperture(3,"C",.6)
    cu=Layer("cu","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",flashes=[Flash(Point(0,0),a)])
    ma=Layer("mask","顶层阻焊",file_function=("soldermask","top"),file_polarity="negative",flashes=[Flash(Point(0,0),a)])
    pa=Layer("paste","顶层钢网",file_function=("paste","top"),file_polarity="positive",flashes=[Flash(Point(0,0),p)])
    dr=Layer("drill","钻孔",drill_depth="through",drill_span=(1,2),drill_plated=True,flashes=[Flash(Point(hole,0),d),Flash(Point(6,0),d)])
    m=Layer("master","未识别",flashes=[Flash(Point(0,0),a)])
    for layer,ext in ((cu,".gtl"),(m,".gpt")):
        path=tmp_path/("board"+ext);path.write_text("synthetic");layer.source=str(path)
    (tmp_path/"board.extrep").write_text(".gpt Top Pad Master")
    b=Board(layers=[cu,ma,pa,dr]);b.explicit_empty_paste["bottom"]="explicit empty"
    b.reported_pad_masters["top"]=m
    return b

def test_complete_exact_pasted_pad_pass(tmp_path):
    b=fixture(tmp_path)
    r=inspect(Snapshot(b));assert r.status=="pass" and r.count==1 and r.holes==2
    assert abs(r.lowest-1.7)<1e-8
    assert direct_review(b)[-1].status==PASS

def test_opening_clear_whole_pad_overlap(tmp_path):
    b=fixture(tmp_path,.9);rs=direct_review(b)
    assert rs[2].status==PASS and rs[-1].status==FAIL
    assert inspect(Snapshot(b)).lowest<0

def test_tangent_wont_pass(tmp_path):
    b=fixture(tmp_path,1.3)
    assert inspect(Snapshot(b)).status=="unknown"

def test_master_missing_role_or_copper_mismatch(tmp_path):
    b=fixture(tmp_path);(tmp_path/"board.extrep").write_text(".gpt Unknown")
    assert inspect(Snapshot(b)).status=="unknown"
    (tmp_path/"board.extrep").write_text(".gpt Top Pad Master")
    b.reported_pad_masters["top"].flashes[0]=Flash(Point(0,0),Aperture(1,"R",2.0001,2))
    assert inspect(Snapshot(b)).status=="unknown"

def test_missing_face_or_overlapping_paste_wont_pass(tmp_path):
    b=fixture(tmp_path);b.explicit_empty_paste.clear()
    assert inspect(Snapshot(b)).status=="unknown"
    b.explicit_empty_paste["bottom"]="empty";b.layers[2].flashes.append(Flash(Point(.1,0),Aperture(2,"R",1,1)))
    assert inspect(Snapshot(b)).status=="unknown"
