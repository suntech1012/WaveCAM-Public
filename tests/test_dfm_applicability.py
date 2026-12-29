from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_applicability import multilayer_proof
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result,PENDING
from clearcam.dfm_cad_checks import mark_attributes

def make():
    p=Point(1,2);a=Aperture(1,"C",1.2)
    return Board(layers=[Layer("t","顶层线路",copper_level=1,flashes=[Flash(p,a)]),
                     Layer("b","底层线路",copper_level=2,flashes=[Flash(p,a)]),
                     Layer("h","钻孔",drill_plated=True,drill_depth="through",drill_span=(1,2),flashes=[Flash(p,Aperture(2,"C",.6))])])

def test_proof_closes_only_single_side_scope():
    b=make();item=dict(id="4.6.2f",title="核对单面板插件孔和焊盘（表12）",scope="单面板插件",check="",evidence="fixture")
    assert multilayer_proof(Snapshot(b)).status=="条件不适用"
    r=enrich_review(b,[(item,Result(PENDING,"missing"))],Facts())[0][1]
    assert r.status=="条件不适用"
    assert enrich_review(b,[(dict(item,scope="所有 PCB"),Result(PENDING,"missing"))],Facts())[0][1].status==PENDING

def test_missing_or_wrong_layers_never_prove_double_side():
    b=make();b.layers[1].flashes=[]
    assert multilayer_proof(Snapshot(b)) is None
    b=make();b.layers[2].drill_plated=None
    assert multilayer_proof(Snapshot(b)) is None
    b=make();b.layers[1].flashes=[Flash(Point(50,50),Aperture(1,"C",1.2))]
    assert multilayer_proof(Snapshot(b)) is None
    b=make();b.layers[2].drill_span=None
    assert multilayer_proof(Snapshot(b)) is None

def test_mark_name_cad_scope_and_coverage():
    b=make()
    b.layers[0].flashes.append(Flash(Point(3,3),Aperture(3,"C",1,pad_function="FIDUCIALPAD")))
    e={"fiducials":[{"side":"top","xy":[3,3],"scope":"global","cad_name":"FID","cad_footprint":True}],"coverage":{"fiducials":True}}
    assert mark_attributes(Snapshot(b),e).status=="规则判定符合"
    e["fiducials"][0]["scope"]="local"
    assert mark_attributes(Snapshot(b),e).status=="风险候选"
    e["fiducials"][0]["cad_name"]="Local Mark"
    e["coverage"]["fiducials"]=False
    assert mark_attributes(Snapshot(b),e).status=="已实测·待补证据"
    e["fiducials"]=[];e["coverage"]["fiducials"]=True
    assert mark_attributes(Snapshot(b),e) is None


def test_shared_physical_leads_require_exact_hole_and_complete_inventory():
    from clearcam.dfm_cad_checks import shared_hole_connections
    b=make()
    b.layers[2].flashes.append(Flash(Point(2,2),Aperture(2,"C",.6)))
    e={"components":[{"ref":"J1","mount":"DIP","physical_lead_ids":["A"]}],"process":{"wire_end_ids":["W1-A"]},
       "coverage":{"components":True,"cad_hole_connections":True},
       "cad_hole_connections":[{"kind":"lead","ref":"J1","lead_id":"A","xy":[1,2],"diameter_mm":.6},
                               {"kind":"wire","lead_id":"W1-A","xy":[2,2],"diameter_mm":.6}]}
    assert shared_hole_connections(b,e,wire_only=True).status=="规则判定符合"
    assert shared_hole_connections(b,e,wire_only=False).status=="规则判定符合"
    e["cad_hole_connections"][1]["xy"]=[1,2]
    assert shared_hole_connections(b,e,wire_only=True).status=="风险候选"
    assert shared_hole_connections(b,e,wire_only=False).status=="风险候选"
    e["cad_hole_connections"][1]["xy"]=[2,2]
    e["components"][0]["physical_lead_ids"].append("B")
    assert shared_hole_connections(b,e,wire_only=True).status=="已实测·待补证据"
    e["cad_hole_connections"][1]["diameter_mm"]=.9
    assert shared_hole_connections(b,e,wire_only=False).status=="已实测·待补证据"
