import pytest
from clearcam.model import Board,Layer,Flash,Draw,Point,Aperture
from clearcam.dfm_npth_source import inspect_npth_source,npth_source_result
from clearcam.dfm_full import enrich_review
from clearcam.dfm_company import Facts,Result

def board():
    ap=Aperture(10,"C",1)
    top=Layer("top","顶层线路",file_function=("copper","l1","top"),copper_level=1,file_polarity="positive",
              flashes=[Flash(Point(5,0),ap)])
    bot=Layer("bot","底层线路",file_function=("copper","l2","bot"),copper_level=2,file_polarity="positive",
              flashes=[Flash(Point(5,0),ap)])
    drill=Layer("drill","钻孔",drill_depth="through",drill_span=(1,2),
                file_function=("mixedplating","1","2"),native_drill_dialect="kicad_mixed",
                native_drill_plating={11:False,12:True},native_drill_function={12:"component"},
                flashes=[Flash(Point(0,0),Aperture(11,"C",1))],
                draws=[Draw(Point(8,0),Point(9,0),Aperture(12,"C",1))])
    return Board(layers=[top,bot,drill])

def test_mixed_pth_slots_npth_for_all_copper_nominal_pass():
    r=inspect_npth_source(board())
    assert r["status"]=="规则判定符合"
    assert r["counts"]=={"pth_slot":1,"npth_round":1}
    assert r["min_gap"]==4 and len(r["rows"])==2

def test_coincident_pad_detected():
    b=board()
    b.layers[0].flashes.append(Flash(Point(0,0),Aperture(22,"C",2)))
    r=inspect_npth_source(b);assert r["status"]=="风险候选" and r["centered_total"]==1

def test_np_slots_and_copper_gap():
    b=board();d=b.layers[2]
    d.native_drill_plating[12]=False
    r=inspect_npth_source(b)
    assert r["counts"]=={"npth_slot":1,"npth_round":1} and r["status"]=="规则判定符合"
    assert len(r["rows"])==4 and r["min_gap"]==2

@pytest.mark.parametrize("change",["unknown","span","level","polarity","duplicate","near","wrong_role","preview"])
def test_untrusted_scope_no_pass(change):
    b=board()
    if change=="unknown":b.layers[2].native_drill_plating[12]=None
    elif change=="span":b.layers[2].drill_span=(1,3)
    elif change=="level":b.layers[1].copper_level=3
    elif change=="polarity":b.layers[0].file_polarity=""
    elif change=="duplicate":b.layers[2].flashes.append(b.layers[2].flashes[0])
    elif change=="near":b.layers[0].flashes=[Flash(Point(1.00005,0),Aperture(10,"C",1))]
    elif change=="wrong_role":b.layers[2].native_drill_function[11]="via"
    elif change=="preview":b.preview_only_reason="preview"
    r=npth_source_result(b)
    assert r is None or r.status!="规则判定符合"

def test_inner_layer_checked_individually():
    b=board();b.layers[1].copper_level=3;b.layers[1].file_function=("copper","l3","bot")
    b.layers[2].drill_span=(1,3);b.layers[2].file_function=("mixedplating","1","3")
    inner=Layer("inner","内层线路",copper_level=2,file_function=("copper","l2","inr"),file_polarity="positive",
        flashes=[Flash(Point(0,0),Aperture(10,"C",1))])
    b.layers.append(inner)
    r=inspect_npth_source(b);assert r["status"]=="风险候选" and r["centered_total"]==1

def test_exact_clause_without_company_numeric_profile():
    row=(dict(id="4.16.10f",title="核对 PTH 与 NPTH 属性及 NPTH 铜盘",scope="有 PTH/NPTH",check="",evidence="源孔属性、孔位和铜层"),Result("待补证据","test"))
    assert enrich_review(board(),[row],Facts())[0][1].status=="规则判定符合"
