from pathlib import Path
import pytest
from clearcam.dfm_bom import read_bom
from clearcam.dfm_source_association import read_native_placement
from clearcam.odb_components import component_records
from clearcam.odb_pin_features import _feature_index
from clearcam.project import load_directory


def test_legacy_windows_csv_and_exact_suffix_designator(tmp_path):
    bom=tmp_path/"bom.csv";bom.write_bytes('Quantity,Designator,Description\n2,"C72A,C72B",Capacitor ±10%\n'.encode("cp1252"))
    r=read_bom(bom)
    assert set(r.index)=={"C72A","C72B"} and not r.issues
    cpl=tmp_path/"pick.csv";cpl.write_bytes('Designator,Layer,Center-X(mil),Center-Y(mil),Rotation,Description\nC72A,TopLayer,1000,2000,90,±10%\n'.encode("cp1252"))
    rows=read_native_placement(cpl,"mil")
    assert rows[0]["ref"]=="C72A" and rows[0]["x_mm"]==25.4
    with pytest.raises(ValueError):read_native_placement(cpl,"mm")


def test_contextual_default_units_and_optional_feature_count():
    raw=b"@0 .comp_mount_type\nCMP 0 1 2 90 N R1 Resistor ;0=1\n"
    with pytest.raises(ValueError):component_records(raw,"top",["PKG"],"fixture")
    r=component_records(raw,"top",["PKG"],"fixture",default_units="INCH")
    assert r[0].x==25.4 and r[0].mount_type=="SMT"
    with pytest.raises(ValueError):component_records(b"UNITS=UNKNOWN\n"+raw,"top",["PKG"],"fixture",default_units="INCH")
    f=b"$0 r10\nP 1 2 0 P 0 0\n"
    with pytest.raises(ValueError):_feature_index(f,{0})
    assert _feature_index(f,{0},default_units="INCH",allow_missing_count=True)[0]["x_mm"]==25.4
    with pytest.raises(ValueError):_feature_index(b"F 2\n"+f,{0},default_units="INCH",allow_missing_count=True)
    with pytest.raises(ValueError):_feature_index(f+b"bad_line\n",{0},default_units="INCH",allow_missing_count=True)


def test_real_amdc_public_odb_and_native_tables():
    root=Path(__file__).resolve().parents[1]/"build/pcba-dfm-rebuild-20261225/stage59-public-AMDC-revF"
    if not (root/"source-manifest.json").is_file():pytest.skip("optional AMDC public corpus missing")
    from hashlib import sha256
    import json
    manifest=json.loads((root/"source-manifest.json").read_text(encoding="utf8"))
    assert len(manifest["files"])==92
    for row in manifest["files"]:
        assert sha256((root/row["path"]).read_bytes()).hexdigest()==row["sha256"]
    bom=read_bom(root/"bom-rev-f.csv");cpl=read_native_placement(root/"pick-place-for-rev-f.csv","mil")
    assert len(bom.index)==484 and not bom.issues and len(cpl)==476 and not any(r.get("issue") for r in cpl)
    b=load_directory(root/"odb")
    assert b.preview_only_reason and len(b.components)==476
    assert {c.refdes for c in b.components}=={c["ref"] for c in cpl}
    assert b.reported_odb_pins["source_records"]==2542 and len(b.reported_odb_pins["matched"])==2359
    assert len(b.reported_odb_pins["unresolved"])==183
    assert b.reported_odb_features["counts"]["linked_features"]==7970
    assert b.reported_odb_features["counts"]["center_agrees"]==2359
    assert not b.reported_odb_features["layer_errors"]
