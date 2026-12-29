"""Evidence requests can share inputs without hiding any unresolved criterion."""
import csv
from collections import Counter
from .dfm_review_style import criterion_groups, unresolved


def _requirements(result):
    atomic = getattr(result, "atomic", None)
    if not atomic or not atomic.needs:
        return None
    bundles = list(dict.fromkeys(n.bundle for n in atomic.needs))
    evidence = "；".join(n.detail for n in atomic.needs)
    return bundles, evidence, atomic.action

# Multi-label, illustrative routing; actual per-rule evidence text remains the
# source of truth and every unresolved rule remains individually traceable.
GROUPS=(
 ("PCB资料（同版Gerber/钻孔/板框/叠层）",("板框","钻孔","孔径","板厚","铜厚","叠层","板材","外形","孔层","成品孔")),
 ("CAD设计资料（网表/位号/引脚/属性）",("CAD","网表","位号","属性","封装","引脚","网络","电压","焊盘映射")),
 ("BOM/坐标/物料规格",("BOM","坐标","器件","物料","料号","本体","连接器","极性","封装")),
 ("工艺路线/生产治具与图纸",("治具","流程","路线","分板","拼板","涂覆","波峰焊","钢网","镭雕","灌封","点胶","工装","过炉")),
 ("检验/首件/实物及过程履历",("目检","首件","样机","切片","检验","履历","过程记录","装配记录","验证报告","烘烤","监控")),
 ("采购/供应商/批准规范资料",("采购","规格书","规范","批准","认证","供应","材料规格","板厂","表面处理","可靠性")),
)
def collect_requests(report,manual=None,advice=None):
    manual=manual or {};advice=advice or {}
    for item,res in report:
        id=item["id"];state,reason=manual.get(id,("未评审",""));ai=advice.get(id)
        if not unresolved(("本地",item["title"],res.status,getattr(ai,"state",""),state,"")):continue
        evidence=str(item.get("evidence",""))
        # Evidence field first; use title too only where it clarifies the
        # otherwise generic evidence wording.
        req = _requirements(res)
        if req:
            labels, detail, action = req
            evidence += "；" + action + "；" + detail
        else:
            text=evidence+" "+str(item["title"])
            labels=[group for group,terms in GROUPS if any(word in text for word in terms)]
        if not labels:labels=["其他专项确认"]
        yield (id,item["title"],"；".join(labels),res.status,evidence,res.measured or "",res.limit or "",res.note)

def group_counts(rows):
    groups=Counter()
    for row in rows:
        groups.update(row[2].split("；"))
    return groups

def save_requests(path,rows):
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f);w.writerow(("规则ID","评审项","资料组（可能多组）","当前状态","原要求证据","实测","限值","当前说明"))
        w.writerows([safe(v) for v in r] for r in rows)

# Each bundle is a request to supply evidence, not an independent DFM verdict.
BUNDLE_NAMES=("板框/CAD制造资料","BOM/坐标/物料规格","生产路线/设备/治具","批准限值/材料与采购要求","检验/试验/实际过程证据")
BUNDLES=(
 (BUNDLE_NAMES[0],("板框","钻孔","孔径","孔层","成品孔","外形","CAD","网表","网络","电压","焊盘映射","走线","铜层","阻焊","图层","位置","属性","叠层","板厚","铜厚")),
 (BUNDLE_NAMES[1],("BOM","坐标","器件","物料","料号","封装","引脚","本体","连接器","极性","位号")),
 (BUNDLE_NAMES[2],("治具","路线","流程","分板","拼板","涂覆","波峰焊","钢网","镭雕","灌封","点胶","工装","过炉","设备","装配","工位")),
 (BUNDLE_NAMES[3],("采购","规格书","规范","批准","认证","供应","材料","板厂","表面处理","可靠性","限值","阈值")),
 (BUNDLE_NAMES[4],("目检","首件","样机","切片","检验","履历","过程记录","验证报告","烘烤","监控","实验","测量","实物","测试方案")),
)
# Explicit requests for all presently supported dynamic criteria; if new criteria
# appear, retain their detail and use fallback routing rather than omit them.
DYNAMIC_NEEDS={
 "板外孔":((0,),"明确生产Profile、同版钻孔角色和完整孔坐标"),
 "孔间净距":((0,3),"完整钻孔及孔用途、批准的最小机械孔边净距"),
 "孔环":((0,3,4),"同版分层铜/钻孔跨层、成品孔径及镀孔类型、适用IPC/采购要求；成品验收需实物证据"),
 "铜到板框":((0,3),"确认生产Profile、完整正负片铜层、批准铜到板边净距"),
 "同层铜净距":((0,3),"完整同层铜图元、批准名义净距；电气约束另需网络及电压"),
 "阻焊桥":((0,3),"真实开窗极性和完整两面阻焊、批准最小阻焊桥"),
 "分层孔环":((0,3,4),"同版层叠/钻孔跨层及孔类型、批准层别最小孔环；实物验收另需检验"),
 "PCBA 识别依据":((0,1),"同版 BOM+坐标、封装/装配状态/安装类型、来源匹配"),
 "SMT 候选焊盘到板边":((0,1,3),"可信生产Profile、同版SMT焊盘身份与完整图层、批准板边限值"),
 "BOM 与坐标核对":((1,),"同版BOM与贴装坐标、明确DNP/变体、原点单位角度约定"),
 "ICT 定心接触直径":((0,1,2,3),"同版测试点属性/网络/坐标、治具针型与接触直径限值、元件轮廓"),
 "分板路径净距":((0,1,2,3),"确认生产拼板、分板路线/刀宽/治具、零件位置与批准净距"),
 "涂覆规划净距":((0,1,2,3),"研发/客户批准涂覆及禁涂区域、同版部件坐标、适用工艺限值"),
 "返修本体避让":((1,2,3),"实际本体尺寸/高度、返修工具尺寸/路径及批准避让限值"),
 "SMT 钢网开口核对":((0,1,2,3),"同版锡膏层与焊盘属性、钢网厚度/规格、批准开口比与工艺限值"),
}

def collect_unified_requests(entries,report=(),*,groups=None):
    """Use the exact same criterion identity as rule_stats; never conflate counts."""
    if groups is None:
        groups=criterion_groups(entries)
    result=[]
    for ident,records in groups.items():
        pending=[r for r in records if unresolved(r[1])]
        if not pending:continue
        key,d,m=pending[0]
        src,title=d[:2]
        explicit = None
        if key[0]=="local":
            item,res=report[key[1]]
            rule_id=item["id"];evidence=item["evidence"]
            explicit = _requirements(res)
            if explicit:
                bundles, detail, action = explicit
                evidence += "；" + detail
            else:
                txt=title+" "+evidence
                bundles=[name for name,words in BUNDLES if any(w in txt for w in words)]
        else:
            rule_id=" / ".join(str(x) for x in (src,title,*m[5:9]) if x not in ("",None))
            req=DYNAMIC_NEEDS.get(title)
            if req:
                bundles=[BUNDLE_NAMES[i] for i in req[0]];evidence=req[1]
            else:
                evidence=d[5] or "动态规则需确认实际适用证据与批准限值"
                bundles=[name for name,words in BUNDLES if any(w in title+" "+evidence for w in words)]
        if not bundles:bundles=["其他专项，需工程师确认资料"]
        def unique(seq):
            return "；".join(dict.fromkeys(str(x) for x in seq if x is not None and str(x).strip()))
        status=unique(r[1][2] for r in pending)
        if not explicit:
            action="算法/专项尚待实现或确认；补资料不保证闭环" if "算法待实现/专项确认" in status else "补齐明确证据并重新评审"
        result.append((rule_id,title,"；".join(bundles),status,evidence,unique(r[2][0] for r in pending),
                       unique(r[2][1] for r in pending),unique((r[2][9] if r[0][0]=="local" else r[1][5]) for r in pending),
                       src,len(pending),len(records),action))
    return result


def dependency_matrix(groups, report):
    """One request per prerequisite, linked to all still-open parent IDs."""
    matrix = {}
    for key, records in groups.items():
        if key[0] != "local" or not any(unresolved(d) for _, d, _ in records):
            continue
        item, result = report[key[1]]
        if getattr(result, "atomic", None):
            for need in result.atomic.needs:
                matrix.setdefault(need, []).append(item["id"])
    return matrix

def save_unified_requests(path,rows):
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(("规则ID/来源准则","评审项","资料组（可重叠）","当前状态","原要求/建议证据","实测","限值","当前说明","来源","未闭环定位记录","本规则全部记录","处理说明"))
        w.writerows([safe(v) for v in r] for r in rows)



# Keep the detailed rule export unchanged. A second view groups identical
# prerequisites, without hiding any open criterion or treating a bundle as proof.
def collect_bundle_requests(rows, matrix=None):
    aliases = {"同版 CAD 属性工作簿": BUNDLE_NAMES[0], "同版制造图层": BUNDLE_NAMES[0],
               "同版装配清单": BUNDLE_NAMES[1], "批准条款限值": BUNDLE_NAMES[3]}
    groups = {}
    by_id = {}
    for index,row in enumerate(rows):
        by_id.setdefault(row[0], []).append(index)
    linked=set()
    def add(bundle, detail, index):
        bundle=aliases.get(bundle,bundle)
        g=groups.setdefault(bundle, {"rules":set(),"requirements":{}})
        g["rules"].add(index)
        g["requirements"].setdefault(detail,set()).add(index)
    for need, ids in (matrix or {}).items():
        for rule_id in ids:
            for i in by_id.get(rule_id, []):
                if need.bundle and need.detail:
                    add(need.bundle,need.detail,i); linked.add(i)
    for i,row in enumerate(rows):
        if i not in linked:
            for bundle in row[2].split("；"):
                if bundle:
                    add(bundle,row[4] or "明确适用资料及批准限值",i)
    def labels(indices):
        return "\n".join(str(rows[i][0]) for i in sorted(indices))
    out=[]
    for bundle,data in groups.items():
        ids=data["rules"]
        evidence="\n".join(f"{detail} → {labels(indices)}" for detail,indices in data["requirements"].items())
        notes="\n".join(f"{rows[i][0]}：{rows[i][3]}；实测 {rows[i][5] or '—'}；限值 {rows[i][6] or '—'}" for i in sorted(ids) if rows[i][5] or rows[i][6])
        out.append((bundle,len(ids),labels(ids),len(data["requirements"]),evidence,notes,"","仅为资料请求；组间可重叠，补资料后需重新评审。"))
    return sorted(out,key=lambda r:(-r[1],r[0]))


def save_bundle_requests(path,rows):
    def safe(v):
        return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(("资料包（一次提交）","关联规则数（可重叠）","关联规则ID","去重后资料需求数","具体资料需求及关联规则","已有实测/限值（不代表闭环）","资料路径/补充说明（填写）","备注"))
        w.writerows([safe(v) for v in r] for r in rows)
