import pytest
from clearcam.model import Board,Layer,Flash,Draw,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_pad_edge import boundary_kind,pad_edge_evidence
from clearcam.dfm_company import Facts,Result
from clearcam.dfm_clause_checks import enrich_clause

def board(pad_role="SMDPAD",gap=.35,explicit=True,micro=False):
    p=[(0,0),(10,0),(10,10),(0,10),(0,0)]
    draws=[Draw(Point(*a),Point(*b),Aperture(1,"C",.01)) for a,b in zip(p,p[1:])]
    if micro:draws[-1]=Draw(Point(0,10),Point(0,.02),Aperture(1,"C",.01))
    profile=Layer("outline","板框",file_function=("profile","np"),file_polarity="positive",draws=draws)
    if not explicit:profile.file_function=()
    cu=Layer("copper","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",
        flashes=[Flash(Point(gap+.5,5),Aperture(2,"R",1,1,pad_function=pad_role))])
    return Board(layers=[profile,cu])

def test_exact_profile_and_pad_proves_violation():
    b=board()
    r=pad_edge_evidence(Snapshot(b),.5)
    assert r.status=="规则判定不符合" and "0.350" in r.measured

@pytest.mark.parametrize("b",[board(explicit=False),board(micro=True)])
def test_unconfirmed_outline_never_hard_fail(b):
    r=pad_edge_evidence(Snapshot(b),.5)
    assert r.status=="风险候选"

def test_threshold_buffer_and_via_no_false_hard_result():
    assert pad_edge_evidence(Snapshot(board(gap=.498)),.5).status=="已实测·待补证据"
    assert pad_edge_evidence(Snapshot(board(pad_role="VIAPAD")),.5) is None

def test_exact_master_matches_only_and_no_override_explicit_via():
    b=board(pad_role="")
    b.reported_pad_masters["top"]=Layer("master","其他",flashes=[Flash(Point(.85,5),Aperture(3,"R",1,1))])
    r=pad_edge_evidence(Snapshot(b),.5)
    assert r.status=="规则判定不符合" and "Pad Master" in r.note
    b.layers[1].flashes[0]=Flash(Point(.85,5),Aperture(2,"R",1,1,pad_function="VIAPAD"))
    assert pad_edge_evidence(Snapshot(b),.5) is None

def test_old_keepout_explicit_report_only_risk(tmp_path):
    b=board(explicit=False);l=b.layers[0]
    l.source=tmp_path/"board.gko";l.source.write_text("dummy")
    (tmp_path/"board.extrep").write_text(".GKO KeepOutLayer\n")
    s=Snapshot(b)
    assert boundary_kind(s)==("同包EXTREP声明KeepOutLayer（非生产Profile）",False)
    assert pad_edge_evidence(s,.5).status=="风险候选"

def test_clause_integration():
    profile={"schema":1,"source":"synthetic","values":dict(edge_trace_pad=.5,edge_copper=.3,wave_width=100,wave_thickness=2,wave_smt_height=4,wave_dip_height=20,wave_track=5)}
    item={"id":"4.3.2","title":"核对禁布区与实际走线铜皮"}
    r=enrich_clause(item,Result("待补证据",""),board(),Facts(),profile,{})
    assert r.status=="规则判定不符合" and "0.350" in r.measured

