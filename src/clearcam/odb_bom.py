"""Read ODB++Design 8.1 BOM associations (§Step Entities, pp.99–103).
An embedded design BOM is evidence for identity mapping, not an approved PLM
record or physical manufacturing/assembly-acceptance assertion.
"""
from collections import Counter, defaultdict
import re

_LIMIT=100000


def _records(data, start, end, leader):
    # A section record's leader marks a new logical item. LNFILE is never read
    # or followed: paths and references remain inert, from this virtual tree.
    lines=data.decode("utf-8",errors="replace").splitlines()
    begins=[i for i,s in enumerate(lines) if s.strip()==start]
    ends=[i for i,s in enumerate(lines) if s.strip() in end]
    if not begins and not ends:return []
    if len(begins)!=1 or len(ends)!=1 or begins[0]>=ends[0]:
        raise ValueError("ambiguous BOM section "+start)
    out=[]; rec=None
    for line in lines[begins[0]+1:ends[0]]:
        line=line.strip()
        if not line or line.startswith("#"):continue
        token,*rest=line.split(None,1)
        value=rest[0].strip() if rest else ""
        if token==leader:
            rec={leader:[value]}
            out.append(rec)
            if len(out)>_LIMIT:raise ValueError("BOM record count exceeds limit")
        elif rec is not None and token in {"CPN","NO_POP","MPN","VND","QLF","CHS","IPN","PKG","QNT"}:
            rec.setdefault(token,[]).append(value)
    return out


def _one(rec, key):
    v=rec.get(key,[])
    if len(v)!=1:return ""
    s=v[0]
    return s if len(s)<=256 and s.isprintable() and "\ufffd" not in s else ""


def parse_bom(data):
    refs=_records(data,"RD_CPN",{"RD_CPN_END"},"REF")
    alts=_records(data,"CPN_MPN",{"CPN_MPN_END","CPN_MN_END"},"CPN")
    parts=_records(data,"CP",{"CP_END"},"CPN")
    ref_rows=[dict(ref=_one(r,"REF"),cpn=_one(r,"CPN"),no_pop=_one(r,"NO_POP")) for r in refs]
    alt_rows=[dict(cpn=_one(r,"CPN"),mpn=_one(r,"MPN"),vendor=_one(r,"VND"),
                   qualification={P:P for P in ("-1","0","1")}.get(_one(r,"QLF"),""),
                   chosen={"0":"0","1":"1"}.get(_one(r,"CHS"),"")) for r in alts]
    part_rows=[dict(cpn=_one(r,"CPN"),ipn=_one(r,"IPN"),package=_one(r,"PKG")) for r in parts]
    return ref_rows,alt_rows,part_rows


def associate_embedded_bom(board,files,base,notes):
    prefix=base+"boms/"
    candidates={name[len(prefix):].split("/")[0]:data for name,data in files.items()
                if name.startswith(prefix) and name.endswith("/bom")
                and len(name[len(prefix):].split("/"))==2 and data is not None}
    if not candidates:return
    active=re.findall(rb"(?im)^\s*AFFECTING_BOM\s*=\s*([^\s\r\n]+)",files.get(base+"stephdr") or b"")
    active_name=active[0].decode("ascii",errors="replace").casefold() if len(active)==1 else ""
    confirmed=bool(active_name and active_name in candidates)
    if confirmed:
        name=active_name
    elif len(candidates)==1 and not active:
        name=next(iter(candidates))
    else:
        board.reported_bom=dict(status="ambiguous",candidates=sorted(candidates))
        notes.add("ODB++ 内嵌BOM有多份或指定版本不存在，未自动采用")
        return
    refs,alts,parts=parse_bom(candidates[name])
    ref_counts=Counter(r["ref"].casefold() for r in refs if r["ref"])
    comp_by={c.refdes:c for c in board.components}
    unique=Counter(c.refdes.casefold() for c in board.components)
    by_cpn=defaultdict(list)
    for alt in alts:
        if alt["cpn"]:by_cpn[alt["cpn"]].append(alt)
    matched=[]; unmatched=[]; invalid=[]; ambiguous=[]; conflicts=[]
    for row in refs:
        ref=row["ref"];cpn=row["cpn"]
        if not ref or not cpn:
            invalid.append(row);continue
        if ref_counts[ref.casefold()]!=1:
            ambiguous.append(row);continue
        comp=comp_by.get(ref)
        if not comp or unique[ref.casefold()]!=1:
            unmatched.append(row);continue
        if comp.do_not_populate is True and row["no_pop"]=="0":
            conflicts.append(ref)
        matched.append(dict(row,component_part_id=comp.part_number,side=comp.side))
    matches={m["ref"] for m in matched}
    wanted={m["cpn"] for m in matched}
    alt_unique={cpn:[a for a in by_cpn[cpn] if a["vendor"] and a["mpn"] and a["qualification"]=="1"] for cpn in wanted}
    # BOM CPN and CMP part_id are different source concepts. Their unequal
    # strings alone are not a discrepancy or a failed manufacturing check.
    report=dict(status="active" if confirmed else "candidate",name=name,source=prefix+name+"/bom",
                source_records=len(refs),matched=matched,unmatched=unmatched,invalid=invalid,
                ambiguous=ambiguous,conflicting_population=conflicts,
                missing_component_refs=sorted(set(comp_by)-matches),
                alternates=alts,customer_parts=parts,
                matched_cpn_count=len(wanted),
                cpn_with_qualified_alternate_count=sum(bool(v) for v in alt_unique.values()))
    board.reported_bom=report
    notes.add("ODB++ 内嵌BOM仅为设计资料；物料资格及实际工艺需另行证明")


def evidence_rows(report):
    if not report:return []
    def row(status,detail):
        return (status,"ODB++ 内嵌 BOM 核对",None,None,"",None,None,"",detail,"本地 BOM","","装配资料")
    if report.get("status")=="ambiguous":
        return [row("待复核","多份内嵌BOM或指定活动版本不存在，未自动采用。")]
    lines=[]
    n=len(report["matched"])
    lines.append(row("资料补充",f"设计BOM {report['source_records']} 条，已按精确位号关联 {n} 条；"
                     f"活动BOM：{'是' if report['status']=='active' else '未明确'}。"
                     "CPN与CMP编号分别保留，不替代生产PLM。"))
    missing=report["missing_component_refs"];unmatched=report["unmatched"]
    if unmatched or missing or report["invalid"] or report["ambiguous"] or report["conflicting_population"]:
        refs="、".join(x["ref"] for x in unmatched[:6])
        lines.append(row("待复核",f"BOM未匹配 {len(unmatched)}（{refs or '无'}），"
                         f"元件未匹配 {len(missing)}，无效记录 {len(report['invalid'])}，"
                         f"重复位号 {len(report['ambiguous'])}，装配标记冲突 {len(report['conflicting_population'])}。"))
    qualified=report["cpn_with_qualified_alternate_count"];ncpn=report["matched_cpn_count"]
    lines.append(row("资料补充" if qualified==ncpn and ncpn else "待补证据",
                     f"已匹配 {ncpn} 种客户料号；内嵌BOM中明确有合格制造商物料 {qualified} 种。"
                     "未声明合格的物料和外形尺寸不由程序猜测。"))
    return lines
