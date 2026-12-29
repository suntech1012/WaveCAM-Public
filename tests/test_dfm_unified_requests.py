from clearcam.dfm_worklist import collect_unified_requests,save_unified_requests,group_counts
from clearcam.dfm_review_style import rule_stats

def local(i,title,status,evidence):
    return ("local",i),("本地工艺",title,status,"—","未评审",evidence),(None,None,"",None,None,"","","","",status,"","")
def dynamic(i,title,status,clause="nominal"):
    return ("ipc",i),("IPC 预检",title,status,"","","缺资料"),(None,None,"",None,None,clause,"IPC","v1","Class 2","","")
def test_rule_count_matches_ui_and_open_only(tmp_path):
    entries=[local(0,"工艺A","算法待实现/专项确认","BOM、坐标"),
             local(1,"工艺B","规则判定符合","实际来源"),
             dynamic(0,"孔间净距","未配置"),dynamic(1,"孔间净距","规则判定符合"),
             dynamic(2,"孔间净距","规则判定不符合","another"),dynamic(3,"孔间净距","待复核","another")]
    report=[({"id":"A","evidence":"BOM、坐标"},None),({"id":"B","evidence":"实际来源"},None)]
    rows=collect_unified_requests(entries,report)
    assert rule_stats(entries)==(4,3)
    assert len(rows)==3 and rows[1][9:11]==(1,2) and rows[2][9:11]==(1,2)
    assert "不保证闭环" in rows[0][-1] and "批准" in rows[1][4]
    f=tmp_path/"out.csv";save_unified_requests(f,rows);assert len(f.read_text(encoding="utf-8-sig").splitlines())==4
    assert group_counts(rows)
def test_dynamic_new_unknown_criterion_does_not_disappear():
    r=collect_unified_requests([dynamic(1,"未知","未配置")])
    assert len(r)==1 and "其他专项" in r[0][2]



def test_bundle_export_deduplicates_exact_needs_and_preserves_every_rule(tmp_path):
    import csv
    from clearcam.dfm_atomic import Need
    from clearcam.dfm_worklist import collect_bundle_requests,save_bundle_requests,BUNDLE_NAMES
    a=("A","A",BUNDLE_NAMES[0],"待补证据","同版资料","0.3mm","≥0.3mm","说明","local",1,1,"补证据")
    b=("B","B",BUNDLE_NAMES[0],"待补证据","同版资料","","","说明","local",1,1,"补证据")
    c=("C","C",BUNDLE_NAMES[1],"待补证据","BOM/CPL","","","说明","ipc",1,1,"补证据")
    need=Need("revision","同版 CAD 属性工作簿","同版CAD及原点")
    grouped=collect_bundle_requests([a,b,c],{need:["A","B","A","closed"]})
    assert len(grouped)==2
    assert grouped[0][:4]==(BUNDLE_NAMES[0],2,"A\nB",1)
    assert "0.3mm" in grouped[0][5] and "closed" not in str(grouped)
    assert grouped[1][2]=="C" and grouped[1][6]==""
    f=tmp_path/"bundle.csv";save_bundle_requests(f,grouped)
    with f.open(encoding="utf-8-sig",newline="") as fd:
        assert len(list(csv.reader(fd)))==3
