from clearcam.dfm_pinmap import small_pad_symmetry
from clearcam.dfm_focus import Snapshot
from clearcam.model import Board,Layer,Point,Aperture,Flash

def board(width=1):
    return Board(layers=[Layer("top","顶层线路",flashes=[
        Flash(Point(1,1),Aperture(1,"R",1,.5)),
        Flash(Point(3,1),Aperture(2,"R",width,.5))])])

def evidence():
    return {"coverage":{"components":True,"smd_pads":True},
        "components":[{"ref":"R1","mount":"SMT","side":"top","xy":[2,1],"small_two_terminal":True}],
        "smd_pads":[{"ref":"R1","pin":"1","side":"top","xy":[1,1]},
                    {"ref":"R1","pin":"2","side":"top","xy":[3,1]}]}

def test_symmetry_pass_with_exact_identity():
    r=small_pad_symmetry(Snapshot(board()),evidence())
    assert r.status=="规则判定符合" and r.measured=="0.000000 mm"

def test_symmetry_detects_unequal_shape():
    r=small_pad_symmetry(Snapshot(board(.8)),evidence())
    assert r.status=="风险候选" and r.xy==(1,1)

def test_incomplete_evidence_never_passes():
    ev=evidence();ev["coverage"]["smd_pads"]=False
    assert small_pad_symmetry(Snapshot(board()),ev).status=="已实测·待补证据"
    ev["smd_pads"][1]["pin"]="1"
    assert small_pad_symmetry(Snapshot(board()),ev).status=="待补证据"

def test_unknown_scope_not_na():
    ev=evidence();del ev["components"][0]["small_two_terminal"]
    assert small_pad_symmetry(Snapshot(board()),ev) is None
    ev["components"][0]["small_two_terminal"]=False
    assert small_pad_symmetry(Snapshot(board()),ev).status=="条件不适用"

def test_offset_from_verified_component_center():
    ev=evidence();ev["components"][0]["xy"]=[2.2,1]
    assert small_pad_symmetry(Snapshot(board()),ev).status=="风险候选"


from clearcam.dfm_pinmap import native_smd_pad_map
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Result,Facts
import pytest

def native_board(width=1):
    return Board(layers=[Layer("top","顶层线路",flashes=[
        Flash(Point(1,1),Aperture(1,"R",1,.5,pad_function="SMDPAD"),component_ref="R1",pin_number="1"),
        Flash(Point(3,1),Aperture(2,"R",width,.5,pad_function="SMDPAD"),component_ref="R1",pin_number="2")])])

def native_evidence():
    e=evidence();e.pop("smd_pads");e["coverage"].pop("smd_pads")
    return e

def native_maps():
    return [dict(ref="R1",mount="SMT",side="top",dnp=False,anchor_xy=[2,1],pins=[
        dict(ref="R1",pin="1",side="top",kind="smd",xy=[1,1],cad_xy=[1,1]),
        dict(ref="R1",pin="2",side="top",kind="smd",xy=[3,1],cad_xy=[3,1])])]

def test_native_map_only_fitted_source_and_face():
    e=native_evidence();s=Snapshot(native_board())
    pads,complete=native_smd_pad_map(s,e,native_maps())
    assert complete and len(pads)==2
    e["smd_pads"]=pads;e["coverage"]["smd_pads"]=complete
    assert small_pad_symmetry(s,e).status=="规则判定符合"
    assert "原生CAD" in small_pad_symmetry(s,e).note

def test_native_map_wired_exact_clause():
    item=dict(id="T21.01",title="核对小规格器件两端焊盘对称性",scope="0603 及以下器件",check="",evidence="test")
    rows=[(item,Result("待补证据","test"))]
    r=enrich_review(native_board(),rows,Facts(),evidence=native_evidence(),native_pin_maps=native_maps())
    assert r[0][1].status=="规则判定符合"
    r=enrich_review(native_board(.8),rows,Facts(),evidence=native_evidence(),native_pin_maps=native_maps())
    assert r[0][1].status=="风险候选"
    e=native_evidence();e["coverage"]["components"]=False
    r=enrich_review(native_board(),rows,Facts(),evidence=e,native_pin_maps=native_maps())
    assert r[0][1].status=="已实测·待补证据"

@pytest.mark.parametrize("conflict",["dnp","anchor","side","duplicate_pin","duplicate_map","cad_offset","wrong_mount","missing_pad"])
def test_native_map_conflict_blocks_automatic_pass(conflict):
    m=native_maps();e=native_evidence();b=native_board()
    if conflict=="dnp":m[0]["dnp"]=True
    elif conflict=="anchor":m[0]["anchor_xy"]=[2.01,1]
    elif conflict=="side":m[0]["side"]="bottom"
    elif conflict=="duplicate_pin":m[0]["pins"][1]["pin"]="1"
    elif conflict=="duplicate_map":m.append(m[0])
    elif conflict=="cad_offset":m[0]["pins"][0]["cad_xy"]=[1.01,1]
    elif conflict=="wrong_mount":m[0]["mount"]="DIP"
    elif conflict=="missing_pad":b.layers[0].flashes.pop()
    assert native_smd_pad_map(Snapshot(b),e,m)==([],False)

def test_native_map_no_unconfirmed_components():
    assert native_smd_pad_map(Snapshot(native_board()),{},native_maps())==([],False)

def test_native_map_incomplete_inventory_no_closure():
    e=native_evidence();e["coverage"]["components"]=False
    pads,complete=native_smd_pad_map(Snapshot(native_board()),e,native_maps())
    assert len(pads)==2 and not complete
