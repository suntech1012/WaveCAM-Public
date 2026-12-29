"""Read same-export Altium design DRC constraints as local context only.
The .RUL is declared design intent, not measured geometry or fabrication limits."""
from pathlib import Path,PureWindowsPath
import math,re
from collections import defaultdict

def parse_design_rules(text):
    if "\x00" in text:return []
    result=[];header_seen=False
    for line in text.splitlines():
        if not line.strip():continue
        if not result and not header_seen and line.startswith("DRC Rules Export File for PCB: "):
            # Report may contain an internal path; never retain or follow it.
            source=PureWindowsPath(line.split(": ",1)[1].strip())
            if source.suffix.casefold()!=".pcbdoc":return []
            header_seen=True;continue
        if len(line)>4096 or len(result)>=1000:return []
        fields={}
        for token in line.strip().strip("|").split("|"):
            key,sep,value=token.partition("=")
            if not sep or key in fields or not value.strip():return []
            fields[key]=value.strip()
        if not {"RuleKind","RuleName","Scope"}<=fields.keys():return []
        kind=fields["RuleKind"]
        if kind not in ("Width","Clearance","SolderMaskExpansion","ShortCircuit"):continue
        if not all(len(fields[k])<=120 and fields[k].isprintable() for k in ("RuleName","Scope")):return []
        record={"kind":kind,"name":fields["RuleName"],"scope":fields["Scope"]}
        if kind=="ShortCircuit":
            if set(fields)!={"RuleKind","RuleName","Scope","Allowed"} or fields["Allowed"] not in ("0","1"):return []
            record["allowed"]=fields["Allowed"]=="1"
        else:
            if set(fields)!={"RuleKind","RuleName","Scope","Minimum"}:return []
            value=re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)[ \t]*(mm|mil)?",fields["Minimum"],re.I)
            if not value:return []
            number=float(value[1])
            if not math.isfinite(number) or abs(number)>100000 or number<0 and kind!="SolderMaskExpansion":return []
            unit=(value[2] or "").lower()
            record.update(raw_min=number,unit=unit,minimum_mm=number if unit=="mm" else number*.0254 if unit=="mil" else None)
        result.append(record)
    return result

def associate_design_rules(board):
    top=[l for l in board.layers if l.kind=="顶层线路"]
    bottom=[l for l in board.layers if l.kind=="底层线路"]
    if len(top)!=1 or len(bottom)!=1 or not top[0].source or not bottom[0].source:return
    a,b=Path(top[0].source),Path(bottom[0].source)
    if a.suffix.lower()!=".gtl" or b.suffix.lower()!=".gbl" or a.parent!=b.parent or a.stem.casefold()!=b.stem.casefold():return
    try:
        m=defaultdict(list)
        for f in a.parent.iterdir():
            if f.stem.casefold()==a.stem.casefold() and f.suffix.lower() in (".rul",".extrep"):m[f.suffix.lower()].append(f)
        if len(m[".rul"])!=1 or len(m[".extrep"])!=1:return
        rules,rep=m[".rul"][0],m[".extrep"][0]
        if any(not f.is_file() or f.is_symlink() or getattr(f,"is_junction",lambda:False)() for f in (rules,rep)):return
        if not (0<rules.stat().st_size<=1<<20 and 0<rep.stat().st_size<=256<<10):return
        t=rep.read_text(encoding="utf-8-sig",errors="replace")
        for ext,role in (("gtl","toplayer"),("gbl","bottomlayer")):
            found=re.findall(r"(?im)^[ \t]*\."+ext+r"[ \t]+([^\r\n]+)",t)
            if len(found)!=1 or re.sub(r"\s+","",found[0]).casefold()!=role:return
        raw=rules.read_bytes()
        for encoding in ("utf-8-sig","gb18030"):
            try:text=raw.decode(encoding);break
            except UnicodeDecodeError:continue
        else:return
        board.reported_design_rules=parse_design_rules(text)
    except (OSError,ValueError,OverflowError):return

def design_rules_text(board):
    entries=board.reported_design_rules
    if not entries:return ""
    labels={"Width":"设计线宽","Clearance":"设计净距","SolderMaskExpansion":"设计阻焊扩展","ShortCircuit":"设计短路许可"}
    output=[]
    for r in entries:
        name=labels[r["kind"]]
        if "allowed" in r:val="允许" if r["allowed"] else "不允许"
        elif r["minimum_mm"] is None:val=f"{r['raw_min']:g}（原文件未明确单位）"
        else:val=f"{r['minimum_mm']:.4f} mm"
        output.append(f"{name}｜{r['name']}｜{r['scope']}：{val}")
    return "同包CAD设计约束（仅参考，没有证明实际DRC已通过，不能替代批准制造限值）。\n"+"\n".join(output)
