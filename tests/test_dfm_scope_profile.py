import json
import pytest
from clearcam.dfm_scope_profile import CORE_IDS,MODULES,MARKER,LEGACY_MARKER,LEGACY_CORE_IDS,select_scope,scope_note
from clearcam.dfm_company import Facts,load_catalog,review

from clearcam.model import Board,Layer,Flash,Aperture,Point


@pytest.fixture
def synthetic_catalog(tmp_path):
    """Public tests must not depend on an employer-specific catalog.

    Use only public routing identifiers already declared in the application,
    generic labels and deliberately synthetic thresholds, never production data.
    """
    ids=sorted(set(CORE_IDS)|{i for _,items in MODULES.values() for i in items})
    rows=[dict(id=i,page=1,title="Synthetic scope test",scope="Fixture only",evidence="Synthetic",check="") for i in ids]
    raw=dict(schema=1,source=MARKER,rules=rows,thresholds=dict(silk=1,dip_low=1,dip_high=2,thin_vcut=1,hole_by_thickness={"1":1},al_width_by_copper={"1":1}))
    p=tmp_path/"synthetic-catalog.json"
    p.write_text(json.dumps(raw,ensure_ascii=False),encoding="utf-8")
    return load_catalog(p)

def test_synthetic_catalog_is_curated(synthetic_catalog):
    c=synthetic_catalog
    assert c["source"]==MARKER and len(c["rules"])==100
    s=select_scope(c,Facts())
    assert len(s["rules"])==47 and len(s["unknown"])==26 and s["default_pending"]==[("波峰焊",9)]
    assert "未纳入本轮，非判定通过" in scope_note(s)
    assert not any(x["id"] in ("T21.20","T21.23","T21.36") for x in c["rules"])

def test_wave_scope_selected_only_when_positive(synthetic_catalog):
    c=synthetic_catalog
    assert len(select_scope(c,Facts(wave_side="底层"))["rules"])==47
    s=select_scope(c,Facts())
    assert ("波峰焊",9) in s["default_pending"] and "实际工艺尚待确认" in scope_note(s)
    s=select_scope(c,Facts(wave_side="无"))
    assert len(s["rules"])==38 and ("波峰焊",9) in s["inactive"]
    s=select_scope(c,Facts(wave_side="无"),{"process":{"wave":True}})
    assert len(s["rules"])==47 and ("波峰焊",9) in s["active"]

def test_bga_positive_source_never_hidden(synthetic_catalog):
    c=synthetic_catalog
    b=Board(layers=[Layer("top","顶层线路",flashes=[Flash(Point(1,1),Aperture(1,"C",.3,pad_function="BGAPAD"))])])
    s=select_scope(c,Facts(process=(("bga",False),)),board=b)
    assert ("BGA",6) in s["active"] and len(s["rules"])==54

def test_glue_or_drive_module_requires_both_absent(synthetic_catalog):
    c=synthetic_catalog
    s=select_scope(c,Facts(process=(("glue",False),)))
    assert ("点胶/驱动模块",1) in s["unknown"]
    s=select_scope(c,Facts(process=(("glue",False),("drive_module",True))))
    assert ("点胶/驱动模块",1) in s["active"]
    s=select_scope(c,Facts(process=(("glue",False),("drive_module",False))))
    assert ("点胶/驱动模块",1) in s["inactive"]

def test_custom_catalog_not_silently_filtered():
    c=dict(source="自定义",rules=[dict(id="4.5.1")])
    assert select_scope(c,Facts())["rules"]==c["rules"]

def test_curated_missing_algorithms_still_explicit(synthetic_catalog):
    c=synthetic_catalog
    rows=review(Board(),c,Facts())
    assert len(rows)==47 and any(res.status=="算法待实现/专项确认" for _,res in rows)


def test_v2_retains_all_catalogue_rules_and_default_core(synthetic_catalog):
    c=synthetic_catalog; s=select_scope(c,Facts()); ids={x["id"] for x in s["rules"]}
    assert {x["id"] for x in c["rules"]}==set(CORE_IDS)|{i for _,v in MODULES.values() for i in v}
    assert len(LEGACY_CORE_IDS-CORE_IDS)==20
    assert {"4.16.1a","4.16.1b","4.16.2","4.16.6","4.16.7","4.16.8","4.16.9","4.16.10a","4.16.10f","4.3.2"}<=ids
    assert set(MODULES["wave"][1])<=ids
    assert "T21.14" not in ids and any(v[0]=="热源与电解电容" for v in s["unknown"])

def test_v2_panel_and_product_specific_positive_evidence(synthetic_catalog):
    c=synthetic_catalog;s=select_scope(c,Facts(split="不拼板"),native_panel_pair={"enabled":True,"transforms":[{}]})
    assert ("生产拼板/分板布局",7) in s["active"] and len(s["rules"])==54
    s=select_scope(c,Facts(process=(("thermal_sensitive",True),("fine_pitch",True))))
    assert {"T21.14","T21.19"}<= {i["id"] for i in s["rules"]}
    s=select_scope(c,Facts(process=(("fine_pitch",False),("bga",False))))
    assert ("细间距或BGA表面处理",1) in s["inactive"]

def test_v1_catalogue_compatibility(synthetic_catalog):
    c=synthetic_catalog;c["source"]=LEGACY_MARKER
    assert len(select_scope(c,Facts())["rules"])==67
