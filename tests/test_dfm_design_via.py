"""Small self-contained KiCad files exercise import -> CAD audit -> checklist."""
import json
from dataclasses import asdict

import pytest

from clearcam.dfm_company import Facts, review
from clearcam.dfm_kicad_cad import audit_cad
from clearcam.project import load_directory


def fixture(folder, *, diameter="0.300", cad_diameter=None, cad_x="1.0004",
            thickness=1.6, cad_thickness=1.6, confirmed=True, change=lambda s: s):
    files = []
    header = "%FSLAX46Y46*%%MOMM*%%TF.FilePolarity,Positive*%"
    for file, role in (("f.gbr", "Copper,L1,Top"), ("b.gbr", "Copper,L2,Bot"), ("edge.gbr", "Profile")):
        files.append(dict(Path=file, FileFunction=role, FilePolarity="Positive"))
        objects = ("X0Y0D02*X4000000Y0D01*X4000000Y3000000D01*X0Y3000000D01*X0Y0D01*"
                   if role == "Profile" else "X1000000Y1000000D03*X3000000Y1000000D03*")
        (folder/file).write_text(f"%TF.FileFunction,{role}*%{header}%ADD10C,0.1*%D10*{objects}M02*", encoding="ascii")
    job = dict(Header=dict(GenerationSoftware=dict(Vendor="KiCad", Application="Pcbnew", Version="9.0.7")),
               GeneralSpecs=dict(ProjectId=dict(Name="test", Revision="R1"), LayerNumber=2,
                                 BoardThickness=thickness, Size=dict(X=4, Y=3)), FilesAttributes=files)
    (folder/"board.gbrjob").write_text(json.dumps(job), encoding="ascii")
    drill = f"""M48
; #@! TF.GenerationSoftware,KiCad,Pcbnew,9.0.7
; #@! TF.FileFunction,Plated,1,2,PTH
FMAT,2
METRIC
; #@! TA.AperFunction,Plated,PTH,ViaDrill
T1C{diameter}
; #@! TA.AperFunction,Plated,PTH,ComponentDrill
T2C0.700
%
G90
G05
T1
X1.000Y1.000
T2
X3.000Y1.000
M30
"""
    (folder/"holes.drl").write_text(change(drill), encoding="ascii")
    path = folder/"board.kicad_pcb"
    path.write_text(f"""(kicad_pcb (version 20241229) (general (thickness {cad_thickness}))
      (footprint "test" (layer "F.Cu") (at 3 -1) (property "Reference" "J1")
        (pad "1" thru_hole circle (at 0 0) (size 1 1) (drill .7) (layers "*.Cu" "*.Mask")))
      (via (at {cad_x} -1) (size .6) (drill {cad_diameter or diameter}) (layers "F.Cu" "B.Cu")))""", encoding="ascii")
    board = load_directory(folder)
    source = dict(confirmed_scope=confirmed, records=[], bom_only=[], standalone_cad=True)
    cad = audit_cad(board, source, path, origin_mode="board", confirmed=confirmed)
    return board, cad["design_smd_inventory"]


def check(board, inv, facts=Facts(), ev=None, table=None, rule="4.16.1a"):
    item = dict(id=rule, title="核对成品过线孔最小尺寸（表22）",
                scope="板厚恰有表列档位且确认孔角色及成品尺寸", check="via_min", evidence="")
    catalog = dict(source="fixture", rules=[item],
                   thresholds=dict(silk=.075, hole_by_thickness=table or {"1.6": .3}))
    return review(board, catalog, facts, native_smd_inventory=inv, evidence=ev)[0][1]


def test_exact_tier_without_mutating_confirmation_or_requiring_pad_separation(tmp_path):
    board, inv = fixture(tmp_path)
    facts = Facts()
    original = asdict(facts)
    r = check(board, inv, facts)
    assert r.status == "规则判定符合" and "名义设计" in r.note and "2/2" in r.note
    assert r.xy == (1., 1.) and "0.30000" in r.measured and "表22" in r.limit
    assert asdict(facts) == original and not facts.drill_role_confirmed and not facts.thickness_mm
    assert check(board, None).status == "已实测·待补证据"
    assert check(board, inv, rule="other").status == "已实测·待补证据"
    assert check(board, inv, table={"1.6": .3, "1.60": .29}).status == "已实测·待补证据"


def test_below_boundary_is_design_failure_without_rounding(tmp_path):
    r = check(*fixture(tmp_path, diameter="0.29972"))
    assert r.status == "规则判定不符合" and "0.29972" in r.measured
    assert "成品孔检验独立" in r.note


def test_conflict_cannot_hide_prior_manual_risk_or_close_rule(tmp_path):
    b, inv = fixture(tmp_path, diameter="0.299999")
    assert "0.299999" in check(b, inv).measured
    r = check(b, inv, Facts(thickness_mm="1.6", drill_role_confirmed=True), {"conflict": True})
    assert r.status == "风险候选" and "未闭环" in r.note


@pytest.mark.parametrize("kwargs", [
    dict(confirmed=False), dict(cad_x="1.0006"), dict(cad_diameter=".29999"),
    dict(thickness=None), dict(thickness=1.55, cad_thickness=1.55), dict(cad_thickness=1.61),
    dict(change=lambda s: s.replace("X3.000Y1.000\n", "")),
    dict(change=lambda s: s.replace("X3.000Y1.000", "X1.000Y1.000")),
    dict(change=lambda s: s.replace("ComponentDrill", "OtherDrill")),
    dict(change=lambda s: s.replace("KiCad", "Other")),
    dict(change=lambda s: s.replace("9.0.7", "9.0.8")),
    dict(change=lambda s: s.replace("M30", "")),
    dict(change=lambda s: s.replace("T1\n", "T1\nT7\n")),
    dict(change=lambda s: s.replace("Plated,1,2", "Plated,1,4")),
])
def test_missing_coverage_or_mismatch_never_closes(tmp_path, kwargs):
    assert check(*fixture(tmp_path, **kwargs)).status in ("待补证据", "已实测·待补证据")


@pytest.mark.parametrize("ev", [
    {"board_revision": "R2"}, {"stale": True}, {"conflict": True},
    {"process": {"finished_thickness_mm": 1.59}},
    {"holes": [{"xy": [1, 1], "role": "via", "plated": False}]},
    {"holes": [{"xy": [1, 1], "role": "via", "diameter_mm": .31}]},
    {"process": {"thickness_mm": 1.59}}, {"holes": [{"xy": [1, 1], "role": "dip"}]},
    {"holes": [{"xy": [1, 1], "role": "via", "finished_size": [.31, .31]}]},
    {"coverage": {"holes": True}},
])
def test_conflicting_manual_inputs_block_even_checked_box(tmp_path, ev):
    b, inv = fixture(tmp_path)
    assert check(b, inv, Facts(thickness_mm="1.6", drill_role_confirmed=True), ev).status == "已实测·待补证据"
    assert check(b, inv, Facts(thickness_mm="1.0", drill_role_confirmed=True),
                 table={"1.0": .2, "1.6": .3}).status == "已实测·待补证据"


@pytest.mark.parametrize("name", ["board.kicad_pcb", "board.gbrjob", "f.gbr", "holes.drl"])
def test_changes_after_confirmation_invalidate_design(tmp_path, name):
    b, inv = fixture(tmp_path)
    with (tmp_path/name).open("ab") as f:
        f.write(b"\n")
    assert check(b, inv).status == "已实测·待补证据"


def test_unloaded_drill_or_modified_roles_block_design(tmp_path):
    b, inv = fixture(tmp_path)
    drill = next(l for l in b.layers if l.kind == "钻孔")
    drill.native_drill_function[2] = "via"
    assert check(b, inv).status == "已实测·待补证据"
    drill.native_drill_function[2] = "component"
    (tmp_path/"other.drl").write_text("M48", encoding="ascii")
    assert check(b, inv).status == "已实测·待补证据"


def _slot_fixture(folder, *, raw_change=lambda x:x, cad_change=lambda x:x):
    fixture(folder)
    path=folder/"holes.drl";src=path.read_text(encoding="ascii")
    src=src.replace("T2C0.700\n%","T2C0.700\n; #@! TA.AperFunction,Plated,PTH,ComponentDrill\nT3C0.600\n%")
    src=src.replace("M30","T3\nX2.000Y1.600G85X2.000Y2.400\nG05\nM30")
    path.write_text(raw_change(src),encoding="ascii")
    path=folder/"board.kicad_pcb";cad=path.read_text(encoding="ascii")
    cad=cad.rstrip()[:-1]+' (footprint "slot" (layer "F.Cu") (at 2 -2) (property "Reference" "J2") (pad "1" thru_hole oval (at 0 0) (size 1 2) (drill oval .6 1.4) (layers "*.Cu" "*.Mask"))))'
    path.write_text(cad_change(cad),encoding="ascii")
    b=load_directory(folder);inv=audit_cad(b,dict(confirmed_scope=True,records=[],bom_only=[],standalone_cad=True),path,origin_mode="board",confirmed=True)["design_smd_inventory"]
    return b,inv


def test_slot_is_reconciled_independently_of_via(tmp_path):
    from clearcam.dfm_design_via import prove_design_holes
    b,inv=_slot_fixture(tmp_path)
    p=prove_design_holes(b,inv,Facts(),{})
    assert (p["total"],p["slots"],p["via_count"],p["component"])==(3,1,1,2)
    r=check(b,inv);assert r.status=="规则判定符合" and "G85" in r.note and "3/3" in r.note
    assert check(b,inv,ev={"holes":[{"xy":[2,2],"role":"dip","shape":"circle"}]}).status!="规则判定符合"


@pytest.mark.parametrize("kw",[
    dict(raw_change=lambda s:s.replace("X2.000Y2.400","X2.000Y2.500")),
    dict(raw_change=lambda s:s.replace("X2.000Y1.600G85X2.000Y2.400\nG05\n","")),
    dict(raw_change=lambda s:s.replace("G05\nM30","M30")),
    dict(raw_change=lambda s:s.replace("ComponentDrill\nT3","ViaDrill\nT3")),
    dict(raw_change=lambda s:s.replace("T3C0.600","T3C0.610")),
    dict(raw_change=lambda s:s.replace("T3\nX2.000","T9\nX2.000")),
    dict(raw_change=lambda s:s.replace("G05\nM30","G05\nX2.000Y1.600G85X2.000Y2.400\nG05\nM30")),
    dict(cad_change=lambda s:s.replace("drill oval .6 1.4","drill oval 1.4 .6")),
    dict(cad_change=lambda s:s.replace("drill oval .6 1.4","drill oval .6 1.4 (offset 0 .1)")),
])
def test_bad_slot_does_not_pass_via(tmp_path,kw):
    b,inv=_slot_fixture(tmp_path,**kw)
    assert check(b,inv).status!="规则判定符合"
