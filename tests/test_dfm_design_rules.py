import zipfile
from clearcam.dfm_design_rules import parse_design_rules,design_rules_text
from clearcam.archive import load_archive,_extract_zip
from clearcam.model import Board

SAMPLE="RuleKind=Clearance|RuleName=Global|Scope=Board|Minimum=7.87\nRuleKind=Clearance|RuleName=Other|Scope=Board|Minimum=23.62\nRuleKind=Width|RuleName=W|Scope=Board|Minimum=10mil\nRuleKind=ShortCircuit|RuleName=S|Scope=Board|Allowed=0\n"
GERBER="%FSLAX24Y24*%\n%MOMM*%\n%ADD10C,1*%\nD10*\nX010000Y020000D03*\nM02*\n"

def test_unit_unknown_and_duplicates_are_not_fabrication_limits():
    r=parse_design_rules("DRC Rules Export File for PCB: C:\\Private\\board.PcbDoc\n"+SAMPLE)
    assert len(r)==4 and r[0]["minimum_mm"] is None and r[1]["minimum_mm"] is None
    assert r[2]["minimum_mm"]==.254 and r[3]["allowed"] is False
    text=design_rules_text(Board(reported_design_rules=r))
    assert "Private" not in text
    assert "未明确单位" in text and "不能替代批准制造限值" in text
    assert parse_design_rules(SAMPLE.replace("RuleName=Global","RuleName=Global|Minimum=9"))==[]

def test_bounded_same_export_only(tmp_path):
    z=tmp_path/"test.zip"; dest=tmp_path/"out";dest.mkdir()
    with zipfile.ZipFile(z,"w") as f:
        f.writestr("board.gtl",GERBER)
        f.writestr("board.gbl",GERBER)
        f.writestr("board.extrep",".GTL Top Layer\n.GBL BottomLayer\n")
        f.writestr("board.rul",SAMPLE)
        f.writestr("big.rul",b"x"*(1024*1024+1))
        f.writestr("../evil.rul",SAMPLE)
    _extract_zip(z,dest)
    assert (dest/"board.rul").exists() and not (dest/"big.rul").exists() and not (tmp_path/"evil.rul").exists()
    b=load_archive(z)
    assert len(b.layers)==2 and len(b.reported_design_rules)==4

def test_wrong_report_role_rejects(tmp_path):
    z=tmp_path/"wrong.zip"
    with zipfile.ZipFile(z,"w") as f:
        f.writestr("board.gtl",GERBER);f.writestr("board.gbl",GERBER)
        f.writestr("board.extrep",".GTL Wrong\n.GBL BottomLayer\n");f.writestr("board.rul",SAMPLE)
    assert not load_archive(z).reported_design_rules
