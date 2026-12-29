import json
import pytest
from clearcam.dfm_ai import Profile
from clearcam.dfm_ai_evidence import AI_PENDING,AI_OK,AI_BAD,packet,pending_review,validated_bundles
from clearcam.dfm_batch_ai import read_advice,prepare_batches,ai_candidates
from clearcam.dfm_company import Result
from clearcam.dfm_review_style import unresolved,bucket

ITEM=dict(id="4.1.5",title="确认 PCB 表面处理与工艺兼容",scope="当前板",check="",evidence="同版表面处理及路线")
P=Profile("fixture","https://fake.invalid/v1","openai","fixture","fake")
def evidence(complete=True):
    return {"ai_review_evidence":[dict(rule="4.1.5",criterion="合成工艺规范允许处理方式甲",criterion_source="合成标准A页1",facts=[dict(source="合成版次B工艺路线",observation="当前产品采用处理方式甲")],complete=complete,applicable=True,source_verified=True)]}
def wrapped(state,ids):
    a=dict(row=1,state=state,note="标准与同版本实际事实相符",evidence_ids=ids)
    return json.dumps({"choices":[{"message":{"content":json.dumps({"items":[a]},ensure_ascii=False)}}]}).encode()
def test_promotion_only_complete_whitelisted_and_no_override():
    r=Result("待补证据","")
    assert pending_review(ITEM,r,evidence(False))==r
    assert pending_review(ITEM,r,evidence()).status==AI_PENDING
    assert pending_review(ITEM,Result("风险候选","缺板框"),evidence()).status=="风险候选"
    assert pending_review(dict(ITEM,title="孔距"),r,evidence())==r
def test_structured_citations_and_ai_status():
    r=pending_review(ITEM,Result("待补证据",""),evidence())
    report=[(ITEM,r)]
    assert ai_candidates(report)==report
    keys,msg=prepare_batches(report,[],str,{},evidence())[0]
    body=json.loads(msg)
    assert [x["id"] for x in body["items"][0]["documentary_evidence"]]==["C","F1"]
    for state in (AI_OK,AI_BAD):
        a=read_advice(wrapped(state,["C","F1"]),P,keys)[ITEM["id"]]
        assert a.state==state
        d=("本地工艺",ITEM["title"],r.status,a.state,"未评审","")
        assert not unresolved(d)
        assert bucket(d)==("ok" if state==AI_OK else "risks")
    for ids in (["C"],["C","fake"],["C","F1","F1"],[]):
        a=read_advice(wrapped(AI_OK,ids),P,keys)[ITEM["id"]]
        assert a.state=="建议人工复核"
    a=read_advice(wrapped(AI_OK,["C","F1"]),P,((1,ITEM["id"],"待补证据"),))[ITEM["id"]]
    assert a.state=="待补证据"
    assert unresolved(("本地工艺",ITEM["title"],"待补证据",AI_OK,"未评审",""))
def test_bad_evidence_rejected():
    d=evidence()["ai_review_evidence"];d[0]["facts"][0]["source"]=""
    with pytest.raises(ValueError):validated_bundles(d)
    r=pending_review(ITEM,Result("待补证据",""),{"ai_review_evidence":d})
    assert r.status=="待补证据"

