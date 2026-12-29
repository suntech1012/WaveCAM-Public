import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_native_smd import inspect_native_smd,native_smd_result,source_smd_summary
from clearcam.dfm_kicad_cad import design_smd_inventory
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result

def board(role="SMDPAD",extra=False):
    top=Layer("top","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",flashes=[
        Flash(Point(2,-3),Aperture(10,"C",1,pad_function=role),component_ref="R1",pin_number="1")])
    bot=Layer("bot","底层线路",file_function=("copper","l2","bot"),file_polarity="positive",flashes=[
        Flash(Point(5,-6),Aperture(11,"C",1,pad_function="COMPONENTPAD"),component_ref="J1",pin_number="1")])
    if extra:top.flashes.append(Flash(Point(8,-9),Aperture(12,"C",1,pad_function="SMDPAD"),component_ref="R2",pin_number="1"))
    return Board(layers=[top,bot])

def cad():
    return dict(issues=[],duplicate_refs=[],footprints=[
        dict(ref="R1",side="top",x=2,y=3,rotation_raw=0,pads=[
            dict(pin="1",kind="smd",layers=["F.Cu","F.Paste"],local_x=0,local_y=0,drill_present=False),
            dict(pin="",kind="smd",layers=["F.Paste"],local_x=1,local_y=1,drill_present=False)])])

def inv():return design_smd_inventory(cad(),(0,0),True)

def test_native_complete_direct_design_pass_without_bom():
    i=inv();assert i["paste_only"]==1 and len(i["records"])==1
    r=inspect_native_smd(Snapshot(board()),i)
    assert r["status"]=="规则判定符合" and r["matched"]==1
    assert source_smd_summary(Snapshot(board())).status=="已实测·待补证据"

@pytest.mark.parametrize("role",["HEATSINKPAD","TESTPAD"])
def test_special_source_role_native_smd_no_drill(role):
    r=inspect_native_smd(Snapshot(board(role)),inv())
    assert r["status"]=="规则判定符合" and r["counts"]["matched_special"]==1

@pytest.mark.parametrize("role",["COMPONENTPAD","VIAPAD"])
def test_contradiction_candidate(role):
    assert native_smd_result(Snapshot(board(role)),inv()).status=="风险候选"

@pytest.mark.parametrize("conflict",["missing","extra","incomplete","unknown_role","missing_source_role","unnamed","wrong_side","source_incomplete"])
def test_incomplete_never_passes(conflict):
    i=inv();b=board()
    if conflict=="missing":i["records"][0]["xy"]=[2.1,-3]
    elif conflict=="extra":b=board(extra=True)
    elif conflict=="incomplete":i["complete"]=False
    elif conflict=="unknown_role":b=board("WASHERPAD")
    elif conflict=="missing_source_role":b=board("")
    elif conflict=="unnamed":i["records"][0]["pin"]=""
    elif conflict=="wrong_side":i["records"][0]["side"]="bottom"
    elif conflict=="source_incomplete":b.layers[1].file_polarity=""
    assert native_smd_result(Snapshot(b),i).status!="规则判定符合"

def test_drilled_smd_conflict_and_no_silent_paste_only_exclusion():
    c=cad();c["footprints"][0]["pads"][0]["drill_present"]=True
    assert native_smd_result(Snapshot(board()),design_smd_inventory(c,(0,0),True)).status=="风险候选"
    c["footprints"][0]["pads"][1]["drill_present"]=True
    i=design_smd_inventory(c,(0,0),True)
    assert i["paste_only"]==0 and len(i["records"])==2

def test_unconfirmed_design_not_pass():
    i=design_smd_inventory(cad(),(0,0),False)
    assert native_smd_result(Snapshot(board()),i).status=="已实测·待补证据"

def test_exact_clause_uses_native_data_without_actual_material():
    row=(dict(id="4.16.10e",title="核对 SMD 焊盘属性",scope="有 SMD",check="",evidence="CAD 焊盘属性"),Result("待补证据","test"))
    assert enrich_review(board(),[row],Facts(),native_smd_inventory=inv())[0][1].status=="规则判定符合"
    assert enrich_review(board(),[row],Facts())[0][1].status=="已实测·待补证据"


def test_colocated_distinct_pins_in_same_footprint_independent_attributes():
    b=board();i=inv()
    b.layers[0].flashes.append(Flash(Point(2,-3),Aperture(13,"C",1,pad_function="SMDPAD"),component_ref="R1",pin_number="2"))
    i["records"].append(dict(i["records"][0],pin="2"))
    r=inspect_native_smd(Snapshot(b),i)
    assert r["status"]=="规则判定符合" and r["matched"]==2 and r["shared_centers"]==1
    i["records"][1]["pin"]="1"
    assert native_smd_result(Snapshot(b),i).status!="规则判定符合"

def test_colocated_different_footprints_not_complete():
    b=board();i=inv()
    b.layers[0].flashes.append(Flash(Point(2,-3),Aperture(13,"C",1,pad_function="SMDPAD"),component_ref="R2",pin_number="1"))
    i["records"].append(dict(i["records"][0],ref="R2"))
    assert native_smd_result(Snapshot(b),i).status!="规则判定符合"

def test_positive_unresolved_region_cannot_erase_nominal_source_flashes(tmp_path):
    from test_dfm_t21_symmetry import audit,TOP
    # A bow-tie region far away has unresolved contour topology, but all
    # source exposures are positive, and both attributed pads remain.
    region="G36*X1200000Y-1200000D02*X1400000Y-1400000D01*X1200000Y-1400000D01*X1400000Y-1200000D01*X1200000Y-1200000D01*G37*"
    b,c=audit(tmp_path,top=TOP.replace("M02*",region+"M02*"))
    i=c["design_smd_inventory"];s=Snapshot(b)
    a=inspect_native_smd(s,i)
    assert a["verified"]==a["total"]==2 and not a["trusted"]["top"] and a["status"]!="规则判定符合"
    assert native_smd_result(s,i).status=="规则判定符合"
    # The original inspect API remains strict for copper geometry consumers.
    assert inspect_native_smd(s,i)["status"]!="规则判定符合"
    i["npth_inventory"]["cad_sha"]="0"*64
    assert native_smd_result(s,i).status!="规则判定符合"


def test_positive_fallback_rejects_clear_exposure_and_tampered_source(tmp_path):
    from test_dfm_t21_symmetry import audit,TOP
    region="G36*X1200000Y-1200000D02*X1400000Y-1400000D01*X1200000Y-1400000D01*X1400000Y-1200000D01*X1200000Y-1200000D01*G37*"
    b,c=audit(tmp_path,top=TOP.replace("M02*","%LPC*%"+region+"M02*"))
    assert native_smd_result(Snapshot(b),c["design_smd_inventory"]).status!="规则判定符合"
    b,c=audit(tmp_path,top=TOP.replace("M02*",region+"M02*"))
    b.layers[0].source.write_text(TOP,encoding="utf8")
    assert native_smd_result(Snapshot(b),c["design_smd_inventory"]).status!="规则判定符合"


def test_rp2040_public_native_nominal_attribute_proof():
    from pathlib import Path
    from clearcam.archive import load_archive
    from clearcam.dfm_source_association import audit_sources
    from clearcam.dfm_kicad_cad import audit_cad
    root=(Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225"
          /"astra-max-public-corpus-20261226/open-manufacturing/easyduino-rp2040")
    if not root.is_dir():pytest.skip("optional public RP2040 corpus not present")
    b=load_archive(root/"Easyduino_RP2040.zip")
    s=audit_sources(b,root/"Easyduino_RP2040_BOM.csv",root/"Easyduino_RP2040_position-top-pos.csv",unit="mm",confirmed=True)
    c=audit_cad(b,s,root/"Easyduino_RP2040.kicad_pcb",origin_mode="board",confirmed=True)
    snap=Snapshot(b);i=c["design_smd_inventory"];a=inspect_native_smd(snap,i)
    assert a["verified"]==a["total"]==188 and not a["extra_smd"] and not all(a["trusted"].values())
    r=native_smd_result(snap,i)
    assert r.status=="规则判定符合" and "铜面几何完整性仍未确认" in r.note
