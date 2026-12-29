from clearcam.dfm_full import enrich_review, process_facts
from clearcam.dfm_company import Facts,Result,PENDING
from clearcam.model import Board

def row(title,scope,key=""):
    return dict(id="fixture",title=title,scope=scope,evidence="fixture",check=key),Result(PENDING,"missing")

def test_scope_unknown_never_na():
    rows=[row("BGA","含 BGA"),row("普通项目","所有 PCB"),row("波峰焊","波峰焊")]
    assert [r.status for _,r in enrich_review(Board(),rows,Facts())]==[PENDING]*3
    result=enrich_review(Board(),rows,Facts(wave_side="无",process=(("bga",False),)))
    assert [r.status for _,r in result]==["条件不适用",PENDING,"条件不适用"]
    result=enrich_review(Board(),rows,Facts(wave_side="底层"),evidence={"process":{"wave":False,"bga":"false"}})
    assert [r.status for _,r in result]==[PENDING]*3

def test_scope_no_false_or():
    assert enrich_review(Board(),[row("驱动模块","有点胶或驱动模块")],Facts(process=(("glue",False),)))[0][1].status==PENDING

def test_manual_metadata_does_not_falsify_complex_clause():
    result=enrich_review(Board(),[row("普通项目","所有 PCB")],Facts(process=(("bga",False),)))
    assert result[0][1].status==PENDING

def test_verified_assembly_absence_and_conflicts():
    rules=[row("BGA","含 BGA"),row("Plugin","有插件"),row("SMT","有 SMT 器件")]
    evidence={"coverage":{"components":True},"components":[{"ref":"R1","mount":"SMT","family":"resistor","bga":False}]}
    result=enrich_review(Board(),rules,Facts(),evidence=evidence)
    assert [x.status for _,x in result]==["条件不适用","条件不适用",PENDING]
    evidence["coverage"]["components"]=False
    assert all(x.status==PENDING for _,x in enrich_review(Board(),rules,Facts(),evidence=evidence))
    evidence["coverage"]["components"]=True
    evidence["components"][0]["family"]="bga"
    assert enrich_review(Board(),rules,Facts(process=(("bga",False),)),evidence=evidence)[0][1].status==PENDING

def test_conflicting_process_declarations_cannot_close():
    rows=[row("波峰焊","波峰焊")]
    assert enrich_review(Board(),rows,Facts(wave_side="无"),evidence={"process":{"wave":True}})[0][1].status==PENDING
