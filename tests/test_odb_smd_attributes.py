from pathlib import Path
from dataclasses import replace
import pytest
from clearcam.odb_smd_attributes import _explicit_smd_indices,result
from clearcam.odb import parse_job
from clearcam.project import load_directory
from clearcam.dfm_company import review,Facts,default_catalog,load_catalog

def test_explicit_smd_boolean_and_count():
    raw=b"UNITS=MM\nF 2\n$0 r10\n@0 .smd\nP 1 2 0 P 0 0 ;0\nP 2 3 0 P 0 0\n"
    assert _explicit_smd_indices(raw,"MM")=={0}
    with pytest.raises(ValueError):_explicit_smd_indices(raw.replace(b";0",b";0=1"),"MM")
    with pytest.raises(ValueError):_explicit_smd_indices(raw.replace(b"F 2",b"F 3"),"MM")
    with pytest.raises(ValueError):_explicit_smd_indices(raw.replace(b"P 1 2 0 P",b"P 1 2 0 N"),"MM")

def root():
    p=Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225/stage59-public-AMDC-revF"
    if not (p/"source-manifest.json").is_file():pytest.skip("optional AMDC public corpus missing")
    return p/"odb"

def test_actual_amdc_odb_design_attribute_closure():
    b=load_directory(root())
    a=b.reported_odb_smd
    assert a["complete"] and a["verified_smd"]==a["surface_pins"]==2000
    assert a["excluded_non_surface"]==542 and a["explicit_source_smd"]==2000
    assert b.preview_only_reason and len(b.reported_odb_pins["unresolved"])==183
    r=result(b);assert r.status=="规则判定符合" and "2000/2000" in r.measured
    def verdict(**kw):
        return next(r for i,r in review(b,load_catalog(default_catalog()),Facts(),**kw) if i["id"]=="4.16.10e")
    assert verdict().status=="规则判定符合"
    assert verdict(evidence={"conflict":True}).status!="规则判定符合"
    b.reported_odb_smd["verified_smd"]=9999
    assert result(b) is None
    b=load_directory(root())
    b.components[0]=replace(b.components[0],x=b.components[0].x+.01)
    assert result(b) is None

def test_source_smd_flag_removal_refuses_closure():
    p=root();files={q.relative_to(p).as_posix().lower():q.read_bytes() for q in p.rglob("*") if q.is_file()}
    key="steps/pcb/layers/top_layer/features";raw=files[key]
    assert b",1=0,2" in raw
    files[key]=raw.replace(b",1=0,2",b",1=0",1)
    b=parse_job(files)
    a=b.reported_odb_smd
    assert a and not a["complete"] and a["verified_smd"]<a["surface_pins"]
    assert result(b).status!="规则判定符合" and b.preview_only_reason
