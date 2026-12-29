"""Rule-specific documentary evidence for nominal AI DFM review, never production acceptance."""
from .dfm_company import Result

AI_PENDING="核准资料·待AI判定"
AI_OK="AI初审判定符合"
AI_BAD="AI初审判定不符合"
# Narrow scope: qualitative selection/compatibility only. Measurement and geometry rules
# must stay algorithmic. Exact id/title pair prevents accidental scope extension.
QUALITATIVE={
 "4.1.5":"确认 PCB 表面处理与工艺兼容",
 "4.2.1":"核对 SMT 封装与贴装工艺适用性",
 "4.2.4":"核对波峰焊器件选型",
 "4.3.1a":"核对元器件安装方式及方向",
 "4.6.2a":"核对波峰焊布局、方向与屏蔽区域",
 "4.6.3":"核对器件相对波峰焊方向",
 "T21.34":"核对轴向安装与特殊姿态固定要求",
 "T21.19":"核对细间距/BGA 与热风整平兼容性",
 "T21.40":"核对 OSP 在压接、回流或返修条件下的适用性",
}

def _text(v,n):
    return isinstance(v,str) and 2<=len(v.strip())<=n and all(x.isprintable() or x in "\n\t" for x in v) and "://" not in v

def validated_bundles(rows):
    if not isinstance(rows,list) or len(rows)>20:
        raise ValueError("AI证据包须为最多20项的列表")
    out={}
    for r in rows:
        if not isinstance(r,dict) or set(r)!={"rule","criterion","criterion_source","facts","complete","applicable","source_verified"}:
            raise ValueError("AI证据字段不完整")
        k=r["rule"]
        if k not in QUALITATIVE or k in out or not _text(r["criterion"],500) or not _text(r["criterion_source"],150):
            raise ValueError("AI规则编号重复/非定性范围/批准条款或来源无效")
        if not all(type(r[x]) is bool for x in ("complete","applicable","source_verified")):
            raise ValueError("AI适用性、完整性和来源验证必须明确")
        facts=r["facts"]
        if not isinstance(facts,list) or not 1<=len(facts)<=8:
            raise ValueError("每条AI证据须有1至8项同版实际事实")
        for x in facts:
            if not isinstance(x,dict) or set(x)!={"source","observation"} or not _text(x["source"],150) or not _text(x["observation"],500):
                raise ValueError("AI事实须包含可追溯来源及实际观察")
        out[k]=r
    return out

def qualifying(item,evidence):
    k=item.get("id")
    if k not in QUALITATIVE or not item.get("title","").startswith(QUALITATIVE[k]):
        return None
    try:b=validated_bundles((evidence or {}).get("ai_review_evidence",[])).get(k)
    except (ValueError,TypeError,KeyError):return None
    return b if b and all(b[z] is True for z in ("complete","applicable","source_verified")) else None

def packet(item,evidence):
    b=qualifying(item,evidence)
    if not b:return None
    return [{"id":"C","source":b["criterion_source"],"text":b["criterion"]}]+[
        {"id":f"F{i}","source":v["source"],"text":v["observation"]} for i,v in enumerate(b["facts"],1)]

def pending_review(item,result,evidence):
    # Never override hard results, known not-applicable scope or geometry risk.
    if result.status not in ("待补证据","算法待实现/专项确认"):
        return result
    q=packet(item,evidence)
    if not q:return result
    return Result(AI_PENDING,f"已确认同版、适用性和条款级证据范围；{len(q)-1} 项事实及1项批准标准待AI定性核对。仅作名义设计/工艺初审，不替代生产验收。")

