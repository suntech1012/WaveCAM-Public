"""Pure synthetic tests for named-package pending selection; no user data."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import pytest
from clearcam.direct_ux import CATEGORY,NamedPending,_encode,_seal,_raw_table,prepare_named
from clearcam.direct_rc import CATEGORY as RC_CATEGORY,DENIED

def fixture():
    def asset(name,digest):
        return dict(name=name,source_sha256=digest,vertices=[[0.,0.,0.],[.1,0.,0.],[0.,.1,0.]],
                    faces=[["rgb_262625",[0,1,2]]])
    named=asset("UX","a"*64);rc=asset("RC","b"*64)
    proof=dict(ref="U3",category=CATEGORY,operator_confirmation_required=True,**DENIED,
               asset="UX",side="top",angle=90.,xy=[4.,4.],source_sha256="a"*64)
    evidence=dict(sources={"gerber":{"sha256":"c"*64}},geometry={"board":"synthetic"},
                  named_pending={"U3":proof},rc_pending={"R1":{}},accepted={"C1":{}},
                  exchange_sha256="d"*64)
    data=_encode({"UX":named});pending=NamedPending(data,sha256(_seal(evidence)+data).digest(),())
    loaded=dict(board=dict(bounds=[0.,0.,10.,10.],thickness=1.6),models=[],
                smt_assets={"RC":rc},smt_models=[
                    dict(ref="R1",asset="RC",side="top",angle=0.,xy=[2.,2.],source_sha256="b"*64,
                         category=RC_CATEGORY,operator_confirmed_fitted=True,**DENIED)],
                rc_static_refs=["R1"],reference_count=1)
    return pending,evidence,loaded

def test_explicit_named_and_existing_rc_remain_independent():
    p,e,a=fixture();old=deepcopy(a)
    result=p.include(a,e,("U3",))
    assert a==old and result["reference_count"]==2
    assert result["rc_static_refs"]==["R1"] and result["named_static_refs"]==["U3"]
    tagged={m["ref"]:m for m in result["smt_models"]}
    assert tagged["R1"]["category"]==RC_CATEGORY and tagged["U3"]["category"]==CATEGORY
    assert all(m["operator_confirmed_fitted"] is True and all(m[k]==v for k,v in DENIED.items()) for m in tagged.values())

@pytest.mark.parametrize("fault",["source","geometry","proof","accepted","rc_pending","package","assets"])
def test_named_evidence_seal(fault):
    p,e,a=fixture()
    if fault=="source":e["sources"]["gerber"]["sha256"]="0"*64
    elif fault=="geometry":e["geometry"]["board"]="changed"
    elif fault=="proof":e["named_pending"]["U3"]["angle"]=180.
    elif fault=="accepted":e["accepted"]={}
    elif fault=="rc_pending":e["rc_pending"]={}
    elif fault=="package":e["exchange_sha256"]="e"*64
    else:p=replace(p,assets=p.assets+b" ")
    with pytest.raises(ValueError):p.include(a,e,("U3",))

@pytest.mark.parametrize("refs",[[],["R1"],["U3","U3"],["U3","SW1"]])
def test_named_selection_must_be_explicit_unique_and_available(refs):
    p,e,a=fixture()
    with pytest.raises(ValueError):p.include(a,e,refs)

@pytest.mark.parametrize("fault",["prior_missing","prior_wrong_category","prior_approval","duplicate","wrong_shape"])
def test_combined_scene_cannot_erase_tags_or_duplicate_models(fault):
    p,e,a=fixture()
    if fault=="prior_missing":a["rc_static_refs"]=[]
    elif fault=="prior_wrong_category":a["smt_models"][0]["category"]=CATEGORY
    elif fault=="prior_approval":a["smt_models"][0]["physical_fit_verified"]=True
    elif fault=="duplicate":a["smt_models"][0]["ref"]="U3";a["rc_static_refs"]=["U3"]
    else:a["smt_assets"]["RC"]["faces"][0][1]=[0,1,8]
    with pytest.raises(ValueError):p.include(a,e,("U3",))

@pytest.mark.parametrize("data",[b"Ref,Val,Unknown\nU3,V,1\n",b"Ref,Ref\nU3,V\n",b"Ref,Val\nU3,V,1\n"])
def test_unsupported_source_schema_is_never_guessed(data):
    with pytest.raises(ValueError):_raw_table(data,["Ref","Val"])

def test_unrelated_lookup_does_not_create_named_candidate():
    rows={"R1":{"identity":{"value":"10k","sku":"C123"}}}
    e={"rejected":{"R1":"no_supported_identity_or_mechanics"}}
    assert prepare_named(rows,{},None,None,None,None,e) is None
    assert e["named_pending"]==e["named_blocked"]=={}

