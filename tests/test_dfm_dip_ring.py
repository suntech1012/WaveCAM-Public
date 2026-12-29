from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_dip_ring import dip_ring_layout

def rules():
    return dict(dip_ring_break1=1,dip_ring_break2=1.5,dip_ring_add1=.6,dip_ring_add2=1,dip_ring_add3=1.4)

def fixture(role=""):
    drill=Layer("drill","钻孔",drill_plated=True,flashes=[Flash(Point(2,2),Aperture(1,"C",.8,pad_function=role))])
    cu=Layer("top","顶层线路",flashes=[Flash(Point(2,2),Aperture(2,"C",1.1))])
    return Board(layers=[drill,cu])

def test_known_dip_diameter_under_table_limit():
    b=fixture("COMPONENTDRILL")
    r=dip_ring_layout(Snapshot(b),b,{},rules())
    assert r.status=="风险候选" and "1.400" in r.limit

def test_pth_is_not_dip_and_not_failure():
    b=fixture()
    r=dip_ring_layout(Snapshot(b),b,{},rules())
    assert r.status=="已实测·待补证据"
    assert dip_ring_layout(Snapshot(b),b,{"holes":[{"xy":[2,2],"role":"via"}]},rules()).status=="已实测·待补证据"
