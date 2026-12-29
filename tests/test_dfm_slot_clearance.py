from clearcam.dfm_slot_clearance import slot_clearance
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board,Layer,Aperture,Flash,Draw,Point

def board_fixture():
    slot=Draw(Point(1,2),Point(2,2),Aperture(1,"C",.4))
    drills=Layer("slots","钻孔",draws=[slot],drill_plated=True)
    pth=Layer("round","钻孔",flashes=[Flash(Point(3,2),Aperture(2,"C",.4,pad_function="COMPONENTDRILL"))],drill_plated=True)
    # Slot's own pad and a neighboring circular DIP-pad on one face.
    cu=Layer("top","顶层线路",flashes=[
        Flash(Point(1.5,2),Aperture(4,"O",1.6,.6)),
        Flash(Point(3,2),Aperture(5,"C",.8,pad_function="COMPONENTPAD"))])
    return Board(layers=[drills,pth,cu])

def test_slot_clearance_ignores_own_pad_and_calculates_actual_edges():
    b=board_fixture()
    r=slot_clearance(Snapshot(b),b,{},.6)
    assert r.status=="已实测·待补证据" and r.xy==(1.5,2)
    assert r.measured.startswith("0.400")
    r=slot_clearance(Snapshot(b),b,{"process":{"shielded_slots":[[1.5,2]]}},.6,"top")
    assert r.status=="风险候选"
    r=slot_clearance(Snapshot(b),b,{"process":{"shielded_slots":[[1.5,2]]}},.6,"bottom")
    assert r is None

def test_unknown_role_and_connected_route_no_false_risk():
    b=board_fixture()
    b.layers[1].flashes[0]=Flash(Point(3,2),Aperture(2,"C",.4))
    r=slot_clearance(Snapshot(b),b,{"process":{"shielded_slots":[[1.5,2]]}},.6,"top")
    assert r.status=="已实测·待补证据"
    b.layers[0].draws.append(Draw(Point(2,2),Point(2,3),Aperture(1,"C",.4)))
    assert slot_clearance(Snapshot(b),b,{},.6) is None

def test_self_slot_only_never_measured_as_neighbor():
    b=board_fixture();b.layers[1].flashes=[]
    assert slot_clearance(Snapshot(b),b,{},.6) is None


def test_complete_fixture_qualified_rule_can_close():
    b=board_fixture()
    for d in b.layers[:2]:d.drill_depth="through"
    e={"holes":[{"xy":[1.5,2],"role":"slot"},{"xy":[3,2],"role":"dip"}],
       "process":{"shielded_slots":[[1.5,2]]},"coverage":{"holes":True,"shielded_slots":True}}
    assert slot_clearance(Snapshot(b),b,e,.3,"top").status=="规则判定符合"
    assert slot_clearance(Snapshot(b),b,e,.4,"top").status=="已实测·待补证据"
    e["coverage"]["holes"]=False
    assert slot_clearance(Snapshot(b),b,e,.3,"top").status=="已实测·待补证据"
    e["coverage"]["holes"]=True
    e["process"]["shielded_slots"]=[]
    assert slot_clearance(Snapshot(b),b,e,.3,"top").status=="条件不适用"
