import pytest
from pathlib import Path
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_native_smd import inspect_native_smd,native_smd_result
from test_dfm_t21_symmetry import audit,FP,TOP

BLANK_PAD='(pad "" smd rect (at 0 1.5) (size 0.5 0.4) (layers "F.Cu"))'
BLANK_FLASH='%TO.P,R1,*%D10*X1000000Y-1150000D03*%TD.P*%'


@pytest.mark.parametrize("variant",["correct","wrong_ref","no_attr","extra","wrong_location","ambiguous_center","unknown_non_smd"])
def test_blank_gerber_pin_requires_exact_explicit_source(tmp_path,variant):
    fp=FP[:-1]+BLANK_PAD+")"
    flash=BLANK_FLASH
    if variant=="wrong_ref":flash=flash.replace("R1,","R2,")
    elif variant=="no_attr":flash=flash.replace("%TO.P,R1,*%","")
    elif variant=="extra":flash+=BLANK_FLASH.replace("X1000000","X1300000")
    elif variant=="wrong_location":flash=flash.replace("Y-1150000","Y-1170000")
    elif variant=="ambiguous_center":flash+="%TO.P,R1,3*%D10*X1000000Y-1150000D03*%TD.P*%";fp=fp[:-1]+BLANK_PAD.replace('pad ""','pad "3"')+")"
    elif variant=="unknown_non_smd":fp+='(footprint "unknown" (layer "F.Cu") (at 1 1) (attr exclude_from_pos_files exclude_from_bom) (fp_text reference "REF**" (at 0 0) (layer "F.Cu")))'
    b,c=audit(tmp_path,fp=fp,top=TOP.replace("M02*",flash+"M02*"))
    i=c["design_smd_inventory"];s=Snapshot(b);r=native_smd_result(s,i)
    assert (r.status=="规则判定符合") == (variant=="correct")
    if variant=="correct":
        assert "3/3" in r.measured
        assert inspect_native_smd(s,i)["status"]!="规则判定符合"
        path=tmp_path/"design.kicad_pcb";path.write_text(path.read_text(encoding="utf8")+"\n",encoding="utf8")
        assert native_smd_result(Snapshot(b),i).status!="规则判定符合"


def test_mobile_whip_real_unnumbered_source_attributes():
    from clearcam.archive import load_archive
    from clearcam.dfm_source_association import audit_sources
    from clearcam.dfm_kicad_cad import audit_cad
    from clearcam.dfm_native_smd_unnumbered import prove_unnumbered_smd
    p=(Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225"
       /"astra-max-public-corpus-20261226/open-manufacturing/mobile-whip")
    if not p.is_dir():pytest.skip("optional public Mobile-Whip corpus is missing")
    b=load_archive(next(p.glob("*.zip")))
    src=audit_sources(b,next(p.glob("BOM*.csv")),next(p.glob("CPL*.csv")),unit="mm",confirmed=True)
    c=audit_cad(b,src,next(p.glob("*.kicad_pcb")),origin_mode="aux",confirmed=True)
    i=c["design_smd_inventory"];s=Snapshot(b);a=inspect_native_smd(s,i)
    assert len(c["parse_issues"])==2 and not i["complete"] and a["verified"]==131 and a["extra_smd"]==4
    proof=prove_unnumbered_smd(s,i,a)
    assert proof["total"]==135 and proof["blank"]==4 and len(proof["exclusions"])==2
    assert native_smd_result(s,i).status=="规则判定符合"
    assert not i["complete"] and a["status"]!="规则判定符合"
