import pytest
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_legend_pad import inspect_legend_pads,direct_legend_pad_violation
from clearcam.dfm_company import Facts,Result
from clearcam.dfm_full import enrich_review

def board(role="SMDPAD",ink_x=0,ink_width=.4):
    cu=Layer("top","顶层线路",file_function=("copper","l1","top"),file_polarity="positive",
        flashes=[Flash(Point(0,0),Aperture(1,"R",2,2,pad_function=role),component_ref="R1",pin_number="1")])
    mask=Layer("mask","顶层阻焊",file_function=("soldermask","top"),file_polarity="negative",
        flashes=[Flash(Point(0,0),Aperture(2,"R",2.2,2.2))])
    legend=Layer("ink","顶层丝印",file_function=("legend","top"),file_polarity="positive",
        flashes=[Flash(Point(ink_x,0),Aperture(3,"R",ink_width,1))])
    return Board(layers=[cu,mask,legend])

def test_robust_positive_exact_pad_no_actual_assembly_required():
    a=inspect_legend_pads(Snapshot(board()))
    assert a["counts"]["robust_component_pad_overlap"]==1
    q=a["best_violation"];assert q["overlap_area_mm2"]==pytest.approx(.4) and q["robust_overlap_mm2"]>0
    r=direct_legend_pad_violation(Snapshot(board()))
    assert r.status=="规则判定不符合" and r.xy==(0,0)

@pytest.mark.parametrize("case",["via","mask_polarity","legend_role","copper_polarity","separate","thin","masked"])
def test_no_false_hard_overlap(case):
    b=board()
    if case=="via":b=board("VIAPAD")
    elif case=="mask_polarity":b.layers[1].file_polarity=""
    elif case=="legend_role":b.layers[2].file_function=()
    elif case=="copper_polarity":b.layers[0].file_polarity=""
    elif case=="separate":b=board(ink_x=5)
    elif case=="thin":b=board(ink_width=.00005)
    elif case=="masked":b.layers[1].flashes[0]=Flash(Point(8,0),Aperture(2,"R",2.2,2.2))
    assert direct_legend_pad_violation(Snapshot(b)) is None

def test_exact_clause_positive():
    row=(dict(id="T21.02",title="核对丝印是否覆盖焊盘",scope="有丝印及同面焊盘",check="silk",evidence="CAD/丝印"),Result("待补证据","test"))
    assert enrich_review(board(),[row],Facts())[0][1].status=="规则判定不符合"


def test_reported_cad_pad_master_positive_legacy_no_x2():
    b=board("")
    b.reported_pad_masters["top"]=Layer("master","其他",flashes=[Flash(Point(0,0),Aperture(15,"R",2,2))])
    a=inspect_legend_pads(Snapshot(b))
    assert a["best_violation"]["identity"]=="同包CAD Pad Master"
    assert direct_legend_pad_violation(Snapshot(b)).status=="规则判定不符合"
    b.reported_pad_masters["top"].flashes.append(Flash(Point(9,0),Aperture(16,"R",2,2)))
    assert direct_legend_pad_violation(Snapshot(b)) is None

def test_master_never_reclassifies_explicit_via():
    b=board("VIAPAD")
    b.reported_pad_masters["top"]=Layer("master","其他",flashes=[Flash(Point(0,0),Aperture(15,"R",2,2))])
    assert direct_legend_pad_violation(Snapshot(b)) is None


def test_legacy_explicit_same_export_role_report_not_filename_guess(tmp_path):
    b=board("")
    b.reported_pad_masters["top"]=Layer("master","其他",flashes=[Flash(Point(0,0),Aperture(15,"R",2,2))])
    for l,suffix in zip(b.layers,(".GTL",".GTS",".GTO")):
        l.file_function=()
        l.source=tmp_path/("board"+suffix)
        l.source.write_text("fixture",encoding="utf8")
    rep=tmp_path/"board.EXTREP"
    rep.write_text(".GTL TopLayer\n.GTS TopSolder\n.GTO TopOverlay\n",encoding="utf8")
    assert direct_legend_pad_violation(Snapshot(b)).status=="规则判定不符合"
    rep.write_text(".GTL TopLayer\n.GTS TopSolder\n.GTO BottomOverlay\n",encoding="utf8")
    assert direct_legend_pad_violation(Snapshot(b)) is None
    rep.write_text(".GTL TopLayer\n.GTS TopSolder\n.GTO TopOverlay\n.GTO TopOverlay\n",encoding="utf8")
    assert direct_legend_pad_violation(Snapshot(b)) is None
    # Explicit contradictory X2 cannot be overridden by report.
    rep.write_text(".GTL TopLayer\n.GTS TopSolder\n.GTO TopOverlay\n",encoding="utf8")
    b.layers[2].file_function=("legend","bot")
    assert direct_legend_pad_violation(Snapshot(b)) is None
