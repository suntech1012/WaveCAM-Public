import json
import pytest
from clearcam.dfm_route_profile import make_profile,load_profile,write_profile,validate_profile,apply_profile,matching_profile_keys
from clearcam.dfm_company import Facts,Result
from clearcam.dfm_full import enrich_review
from clearcam.model import Board

def profile():
    return make_profile("产品族","R02","已批准装配变体A",{"smt":True,"coating":False},{"wave_side":"无","split":"不拼板"})

def test_profile_roundtrip_explicit_values(tmp_path):
    p=tmp_path/"route.json";write_profile(p,profile())
    assert load_profile(p)==profile()
    assert profile()["flags"]["coating"] is False
    assert profile()["flags"]["test"] is None
    assert "bga" not in profile()["flags"] and "mask_openings" not in profile()["flags"]

def test_unknown_and_preview_do_not_change():
    flags={"test":True,"coating":True,"bga":True};settings={"wave_side":"底层"}
    f,s,changes=apply_profile(flags,settings,profile())
    assert f==flags and s==settings and len(changes)==4
    f,s,changes=apply_profile(flags,settings,profile(),confirmed=True)
    assert f["test"] is True and f["bga"] is True and not f["coating"] and f["smt"]
    assert s=={"wave_side":"无","split":"不拼板"}
    assert ("coating",True,False) in changes

def test_profile_provenance_tracks_only_unchanged_known():
    f,s,_=apply_profile({}, {},profile(),confirmed=True)
    assert matching_profile_keys(profile(),f,s)==("coating","panel","smt","wave")
    f["coating"]=True;s["wave_side"]="顶层"
    assert matching_profile_keys(profile(),f,s)==("panel","smt")
    assert matching_profile_keys(None,f,s)==()

@pytest.mark.parametrize("mutation",["integer","text","unknown","physical","setting","schema","empty","control"])
def test_reject_misleading_profile(mutation):
    d=profile()
    if mutation=="integer":d["flags"]["coating"]=0
    elif mutation=="text":d["flags"]["coating"]="no"
    elif mutation=="unknown":d["flags"]["future_process"]=False
    elif mutation=="physical":d["flags"]["bga"]=False
    elif mutation=="setting":d["settings"]["wave_side"]="unknown"
    elif mutation=="schema":d["schema"]=True
    elif mutation=="empty":d["revision"]=""
    elif mutation=="control":d["scope"]="invalid\ntext"
    with pytest.raises(ValueError):validate_profile(d)

def test_duplicate_json_fields_rejected(tmp_path):
    p=tmp_path/"bad.json";p.write_text('{"schema":1,"schema":1}',encoding="utf8")
    with pytest.raises(ValueError):load_profile(p)

def test_scope_explicit_route_and_positive_conflict():
    f,s,_=apply_profile({}, {},profile(),confirmed=True)
    facts=Facts(split=s["split"],wave_side=s["wave_side"],process=tuple(f.items()),
                route_profile_label="产品族 / R02",route_profile_keys=matching_profile_keys(profile(),f,s))
    rows=[(dict(id="x",title="测试",scope=scope,check="",evidence="test"),Result("待补证据","test"))
          for scope in ("采用三防涂覆","有测试方案","采用波峰焊","有生产拼板或镜像排布")]
    r=enrich_review(Board(),rows,facts)
    assert [x.status for _,x in r]==["条件不适用","待补证据","条件不适用","条件不适用"]
    assert "产品族 / R02" in r[0][1].note
    r=enrich_review(Board(),rows,facts,evidence={"process":{"coating":True,"wave":True,"panel":True}})
    assert all(x.status=="待补证据" for _,x in r)


def test_compound_wire_or_dip_scope_needs_both_absent():
    row=(dict(id="y",title="测试",scope="有导线、插件",check="",evidence="test"),Result("待补证据","test"))
    assert enrich_review(Board(),[row],Facts(process=(("wire",False),)))[0][1].status=="待补证据"
    assert enrich_review(Board(),[row],Facts(process=(("wire",False),("dip",True))))[0][1].status=="待补证据"
    assert enrich_review(Board(),[row],Facts(process=(("wire",False),("dip",False))))[0][1].status=="条件不适用"
