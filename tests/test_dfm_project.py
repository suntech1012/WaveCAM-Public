from pathlib import Path
from clearcam.dfm_project import associate,load_assembly,read_rows
from clearcam.dfm_bom import BomResult,read_bom
from clearcam.model import Bounds

def materials():
 return BomResult(2,1,1,(),(),{"R1":("normal",(2,)),"R2":("dnp",(3,))},{"R1":"00123","R2":"00123"})
def fixtures():
 return ([dict(ref="R1",x=10,y=20,angle=90,side="top"),dict(ref="R2",x=11,y=20,angle=0,side="bottom")],
         [dict(code="00123",width=1,length=2,height=.5,mount="SMT",family="RESISTOR")])
def test_explicit_and_dnp():
 p,s=fixtures()
 r=associate(materials(),p,s,confirmed=True,board_bounds=Bounds(0,0,50,50))
 assert r.coverage and len(r.components)==1 and r.components[0]["size"]==[1.,2.] and r.components[0]["height"]==.5
 assert not associate(materials(),p,s).coverage
 assert not associate(materials(),p,s,confirmed=True,board_bounds=Bounds(0,0,5,5)).coverage
def test_ambiguous_input_never_complete():
 p,s=fixtures()
 assert not associate(materials(),p+[p[0]],s,confirmed=True).coverage
 assert not associate(materials(),p,s+s,confirmed=True).coverage
 assert not associate(materials(),p,[dict(s[0],height="unknown")],confirmed=True).coverage
 assert not associate(materials(),p,[dict(s[0],family="")],confirmed=True).coverage

def test_end_to_end_csv(tmp_path):
 bom=tmp_path/"bom.csv";bom.write_text("RefDes,Material Code,DNP,Qty\nR1,00123,no,1\nR2,00123,yes,1\n",encoding="utf-8")
 positions=tmp_path/"pos.csv";positions.write_text("RefDes,Center X mm,Center Y mm,Board CCW Deg,Side\nR1,10,20,90,top\nR2,11,20,0,bottom\n",encoding="utf-8")
 lib=tmp_path/"lib.csv";lib.write_text("Material Code,Body Width mm,Body Length mm,Body Height mm,Mount Type,Family\n00123,1,2,0.5,SMT,RESISTOR\n",encoding="utf-8")
 assert read_bom(bom).materials["R1"]=="00123"
 r=load_assembly(bom,positions,lib,confirmed=True)
 assert r.coverage and r.components[0]["material"]=="00123"

def test_explicit_small_package_flag():
 p,s=fixtures()
 r=associate(materials(),p,[dict(s[0],small_two_terminal="yes")],confirmed=True)
 assert r.coverage and r.components[0]["small_two_terminal"] is True
 r=associate(materials(),p,[dict(s[0],small_two_terminal="unknown")],confirmed=True)
 assert "small_two_terminal" not in r.components[0]

def test_pad_mapping_requires_exact_refs_and_centres(tmp_path):
 from clearcam.dfm_project import load_pad_map
 import pytest
 p=tmp_path/"pads.csv"
 p.write_text("RefDes,Pin,Center X mm,Center Y mm,Side\nR1,1,1,2,top\nR1,2,2,2,top\n",encoding="utf-8")
 comps=[{"ref":"R1","mount":"SMT","side":"top"}]
 r=load_pad_map(p,comps,confirmed=True)
 assert len(r)==2 and r[0]["pin"]=="1"
 with pytest.raises(ValueError):load_pad_map(p,comps,confirmed=False)
 with pytest.raises(ValueError):load_pad_map(p,[dict(comps[0],side="bottom")],confirmed=True)


def test_scope_coverage_separate_from_missing_geometry():
 p,s=fixtures()
 r=associate(materials(),[],[dict(s[0],height=None,bga="no",moisture="no")],confirmed=True)
 assert not r.coverage and r.scope_coverage
 assert not r.components and r.scope_items==[{"ref":"R1","material":"00123","mount":"SMT","family":"resistor","bga":False,"moisture":False}]
 assert not associate(materials(),[],s+s,confirmed=True).scope_coverage
 assert not associate(materials(),[dict(p[0],ref="EXTRA")],s,confirmed=True).scope_coverage
 assert not associate(materials(),[],s,confirmed=False).scope_coverage

def test_bom_material_only_import(tmp_path):
 bom=tmp_path/"bom.csv";bom.write_text("RefDes,Material Code,DNP,Qty\nR1,00123,no,1\n",encoding="utf-8")
 lib=tmp_path/"lib.csv";lib.write_text("Material Code,Mount Type,BGA Package,Moisture Sensitive,Small Two Terminal\n00123,SMT,no,no,no\n",encoding="utf-8")
 result=load_assembly(bom,None,lib,confirmed=True)
 assert result.scope_coverage and not result.coverage
 assert result.scope_items[0]["bga"] is False
 assert result.scope_items[0]["small_two_terminal"] is False

def test_explicit_supplier_sku_scope_not_enterprise_code(tmp_path):
    bom=tmp_path/"bom.csv";bom.write_text("RefDes,Qty,LCSC,MPN,DNP\nR1,1,C111,PART-A,no\n",encoding="utf8")
    lib=tmp_path/"supplier.csv";lib.write_text("LCSC SKU,MPN,Specification Source,Mount Type,Small Two Terminal,Family\nC111,PART-A,https://example.test/spec,SMT,yes,RESISTOR\n",encoding="utf8")
    a=load_assembly(bom,None,lib,confirmed=True,identity_kind="sku")
    assert a.scope_coverage and not a.coverage and a.scope_items[0]["material"]=="LCSC:C111"
    assert a.scope_items[0]["supplier_sku"]=="C111" and a.scope_items[0]["mpn"]=="PART-A"
    assert a.scope_items[0]["small_two_terminal"] is True
    assert not load_assembly(bom,None,lib,confirmed=False,identity_kind="sku").scope_coverage
    bom.write_text("RefDes,Qty,LCSC,MPN,DNP\nR1,1,C111,OTHER,no\n",encoding="utf8")
    assert not load_assembly(bom,None,lib,confirmed=True,identity_kind="sku").scope_coverage
    bom.write_text("RefDes,Qty,LCSC,MPN,DNP\nR1,1,C111,PART-A,no\n",encoding="utf8")
    lib.write_text(lib.read_text(encoding="utf8").replace("https://example.test/spec","unknown"),encoding="utf8")
    assert not load_assembly(bom,None,lib,confirmed=True,identity_kind="sku").scope_coverage


def test_public_nano_verified_sku_material_coverage(tmp_path):
    from clearcam.dfm_t21_parts import verified_parts
    import csv
    p=(Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225"
       /"astra-max-public-corpus-20261226/open-manufacturing/easyduino-nano")
    if not p.is_dir():
        import pytest
        pytest.skip("optional public Nano corpus missing")
    library=tmp_path/"supplier.csv"
    with library.open("w",encoding="utf8",newline="") as f:
        w=csv.writer(f);w.writerow(["LCSC SKU","MPN","Specification Source","Mount Type","Small Two Terminal","Family"])
        fam={"C52923":"MLCC","C1525":"MLCC","C1555":"MLCC","C25905":"RESISTOR","C25104":"RESISTOR","C4109":"RESISTOR",
             "C434447":"LED","C2837790":"DIODE","C914087":"FUSE","C520860":"SWITCH"}
        for sku,q in verified_parts().items():
            w.writerow([sku,q["mpn"],q["package_source"],"SMT","yes" if q["scope"]=="small_two_terminal" else "no",fam[sku]])
    a=load_assembly(next(p.glob("*BOM.csv")),None,library,confirmed=True,identity_kind="sku")
    assert len(a.nominal_scope_items)==24 and a.nominal_count==31 and not a.scope_coverage and not a.coverage
    assert sum(r.get("small_two_terminal") is True for r in a.nominal_scope_items)==23
    assert all(r.get("mount")=="SMT" for r in a.nominal_scope_items)
    assert not a.scope_items and a.fitted==0

def test_explicit_fitted_only_declaration_is_not_inferred(tmp_path):
    bom=tmp_path/"bom.csv";lib=tmp_path/"lib.csv"
    bom.write_text("RefDes,Qty,Material Code\nR1,1,00123\n",encoding="utf8")
    lib.write_text("Material Code,Mount Type,Family\n00123,SMT,RESISTOR\n",encoding="utf8")
    uncertain=load_assembly(bom,None,lib,confirmed=True)
    assert not uncertain.scope_coverage and len(uncertain.nominal_scope_items)==1 and uncertain.fitted==0
    accepted=load_assembly(bom,None,lib,confirmed=True,fitted_only_confirmed=True)
    assert accepted.scope_coverage and len(accepted.scope_items)==1 and accepted.fitted==1
    assert not load_assembly(bom,None,lib,confirmed=False,fitted_only_confirmed=True).scope_coverage
    bom.write_text("RefDes,Qty,Material Code,DNP\nR1,1,00123,\nR2,1,00123,yes\n",encoding="utf8")
    assert not load_assembly(bom,None,lib,confirmed=True,fitted_only_confirmed=True).scope_coverage
