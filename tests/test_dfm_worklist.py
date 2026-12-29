import csv
from clearcam.dfm_company import Result
from clearcam.dfm_worklist import collect_requests,group_counts,save_requests

def test_every_unresolved_rule_preserved_and_group_overlap(tmp_path):
    a={"id":"1","title":"核对器件封装","evidence":"BOM、CAD属性、治具与检验"}
    b={"id":"2","title":"核对板材","evidence":"板材规格书"}
    c={"id":"3","title":"核对本体","evidence":"器件本体"}
    report=[(a,Result("待补证据","待补")), (b,Result("算法待实现/专项确认","未实现")), (c,Result("风险候选","已定位"))]
    rows=list(collect_requests(report,{"3":("人工确认不符合","已核")}))
    assert [r[0] for r in rows]==["1","2"]
    assert sum(group_counts(rows).values())>len(rows)
    output=tmp_path/"work.csv";save_requests(output,rows)
    assert len(list(csv.reader(output.open(encoding="utf-8-sig"))))==3
