import pytest
from pathlib import Path
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_t21_bom_source import analyze,result
from clearcam.dfm_company import review,Facts,PENDING,CANDIDATE
from clearcam.dfm_scope_profile import MARKER
from test_dfm_t21_symmetry import audit,TOP,BOM,RULE

def run(b,proof):
    cat=dict(source=MARKER,thresholds={"silk":None},rules=[RULE])
    return review(b,cat,Facts(),native_bom_scope=proof)[0][1]

def test_bom_nominal_without_cad_confirmation(tmp_path):
    b,_=audit(tmp_path)
    p=analyze(Snapshot(b),tmp_path/"bom.csv");assert p
    assert run(b,p).status==PENDING
    p["confirmed"]=True
    r=run(b,p);assert r.status=="规则判定符合" and "1/1" in r.measured
    assert "无CAD/坐标" in r.note
    # Assembly evidence conflict must not be silently ignored.
    assert result(Snapshot(b),p,{"components":[{"ref":"R1"}]},None).status==PENDING
    (tmp_path/"bom.csv").write_text(BOM+"\n",encoding="utf8")
    assert run(b,p).status==PENDING

@pytest.mark.parametrize("variant",["bom_missing","wrong_sku","blank_identity","unknown_role","extra","clear","dnp"])
def test_incomplete_source_never_proves_bom_scope(tmp_path,variant):
    bom=BOM;top=TOP
    if variant=="bom_missing":bom=BOM+"R2,1,C25905\n"
    elif variant=="wrong_sku":bom=BOM.replace("C25905","C999")
    elif variant=="blank_identity":top=TOP.replace("TO.P,R1,2","TO.P,R1,")
    elif variant=="unknown_role":top=TOP.replace("SMDPad,CuDef","WasherPad")
    elif variant=="extra":top=TOP.replace("M02*","D10*%TO.P,R2,1*%X900000Y-1000000D03*M02*")
    elif variant=="clear":top=TOP.replace("M02*","%LPC*%D10*X1000000Y-1000000D03*M02*")
    elif variant=="dnp":bom="Reference,Qty,LCSC,DNP\nR1,1,C25905,yes\n"
    b,_=audit(tmp_path,bom=bom,top=top)
    assert analyze(Snapshot(b),tmp_path/"bom.csv") is None

def test_nominal_shape_mismatch_is_candidate(tmp_path):
    b,_=audit(tmp_path,top=TOP.replace("11R,0.5X0.4","11R,0.4X0.5"))
    p=analyze(Snapshot(b),tmp_path/"bom.csv")
    assert p and run(b,dict(p,confirmed=True)).status==CANDIDATE

def test_real_public_bom_only_nano():
    from clearcam.archive import load_archive
    p=(Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225"
       /"astra-max-public-corpus-20261226/open-manufacturing/easyduino-nano")
    if not p.is_dir():pytest.skip("optional public Nano corpus missing")
    b=load_archive(next(p.glob("*.zip")))
    proof=analyze(Snapshot(b),next(p.glob("*BOM.csv")))
    assert proof and len(proof["rows"])==31
    from collections import Counter
    assert Counter(r["scope"] for r in proof["rows"])=={"small_two_terminal":23,"multi_pin":7,"larger":1}
    r=run(b,dict(proof,confirmed=True))
    assert r.status=="规则判定符合" and "23/23" in r.measured
