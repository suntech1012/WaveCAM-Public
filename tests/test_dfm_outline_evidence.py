import pytest
from clearcam.model import Board,Layer,Point,Aperture,Draw
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_outline_evidence import outline_evidence
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result

def make_board(gap=0,explicit=True):
    p=[(0,0),(10,0),(10,5),(0,5),(0,gap)]
    l=Layer("outline","板框",file_function=("profile","np") if explicit else (),file_polarity="positive",
        draws=[Draw(Point(*a),Point(*b),Aperture(1,"C",.01)) for a,b in zip(p,p[1:])])
    return Board(layers=[l])

def test_original_gap_location_not_manufacturing_repair():
    b=make_board(.02)
    snap=Snapshot(b);r=outline_evidence(snap)
    assert r.status=="风险候选" and r.xy==pytest.approx((0,.01))
    assert "0.02000" in r.note
    assert b.layers[0].draws[-1].end.y==pytest.approx(.02)

@pytest.mark.parametrize("explicit",[True,False])
def test_closed_geometry_not_mechanical_approval(explicit):
    r=outline_evidence(Snapshot(make_board(explicit=explicit)))
    assert r.status=="已实测·待补证据" and "10.000 × 5.000" in r.measured
    assert "50.000" in r.note

def test_large_gap_never_invent_closure():
    assert outline_evidence(Snapshot(make_board(.2))) is None

def test_rule_integration():
    row=(dict(id="4.1.4a",title="核对单板形状、结构和制造边界",scope="所有 PCB",check="",evidence="已确认板框、外形图"),Result("待补证据",""))
    r=enrich_review(make_board(.02),[row],Facts())[0][1]
    assert r.status=="风险候选" and r.xy==pytest.approx((0,.01))

