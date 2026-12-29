"""Design-only SMD pad attribute check: native CAD vs current Gerber.
No assumption of populated part, MPN, solder alloy, via fill, or physical quality.
"""
from collections import defaultdict,Counter
from math import dist
from shapely import Point
from .model import Flash
from .dfm_company import Result,CANDIDATE

_PRIMARY={"SMDPAD","BGAPAD"}
# Explicit special copper role can coexist with an SMD native CAD pad. The
# native no-drill pad attribute, not the special purpose name itself, proves
# SMD rather than thru/via. Other source roles are not assumed.
_SPECIAL={"HEATSINKPAD","TESTPAD"}
_CONFLICT={"VIAPAD","COMPONENTPAD"}
def _role(obj):
    return str(obj.aperture.pad_function).replace("_","").upper()

def _point(obj):
    return obj.center.x,obj.center.y

def _trusted(layer,side):
    l=layer.layer
    if not l or not layer.complete or l.file_polarity!="positive":return False
    fn=l.file_function
    return len(fn)>=3 and fn[0]=="copper" and fn[2] in (("top",) if side=="top" else ("bot","bottom"))

def source_smd_summary(snapshot):
    counts=Counter();first=None
    for side in ("top","bottom"):
        cu=snapshot.face(side,"线路")
        for g,f in cu.shapes:
            if isinstance(f,Flash) and _role(f) in _PRIMARY and g.covers(Point(*_point(f))):
                counts[side]+=1
                if first is None:first=_point(f)
    if not counts:return None
    n=sum(counts.values())
    return Result("已实测·待补证据",f"Gerber源明确标识且保留的SMD/BGA铜焊盘 {n} 个（顶 {counts['top']} / 底 {counts['bottom']}）；"
        "尚无同版完整原生CAD焊盘属性，不能确认所有原始SMD Pad均不含TH/via属性。",first,f"{n} 个源焊盘","CAD SMD Pad 不含 TH/via 属性")

def inspect_native_smd(snapshot,inventory):
    if not inventory or inventory.get("enabled") is not True:return None
    records=inventory.get("records",[])
    if not records:return None
    lookup=defaultdict(list);original=set()
    surfaces={side:snapshot.face(side,"线路") for side in ("top","bottom")}
    trusted={side:_trusted(layer,side) for side,layer in surfaces.items()}
    for side,layer in surfaces.items():
        for i,(g,f) in enumerate(layer.shapes):
            if not isinstance(f,Flash):continue
            key=(side,f.component_ref,f.pin_number);role=_role(f)
            lookup[key].append((i,g,f,role))
            if role in _PRIMARY:original.add((side,i))
    used=set();seen=set();rows=[]
    owners=defaultdict(set);locations=Counter()
    for x in records:
        loc=(x.get("side"),round(x["xy"][0],5),round(x["xy"][1],5))
        owners[loc].add(x.get("ref"));locations[loc]+=1
    counts=Counter();first=None
    for r in records:
        p=tuple(r["xy"]);side=r.get("side");ref=r.get("ref");pin=r.get("pin")
        rec=dict(r);state="unmatched"
        loc=(side,round(p[0],5),round(p[1],5))
        identity=(loc,ref,pin)
        # A shared nominal land center within one footprint can independently
        # declare distinct pins (USB shield/power pairs). Match each explicit
        # identity to its own source flash; do not imply electrical clearance.
        if side in surfaces and ref and pin and identity not in seen and len(owners[loc])==1:
            hits=[(i,g,f,role) for i,g,f,role in lookup.get((side,ref,pin),[])
                  if dist(_point(f),p)<=.002 and g.covers(Point(*_point(f)))]
            if len(hits)==1 and (side,hits[0][0]) not in used:
                i,g,f,role=hits[0];used.add((side,i));seen.add(identity)
                rec.update(source_xy=list(_point(f)),source_role=role,delta_mm=dist(p,_point(f)))
                if r.get("drill_present") is True or role in _CONFLICT:
                    state="attribute_conflict"
                elif role in _PRIMARY and r.get("drill_present") is False:
                    state="matched_smd"
                elif role in _SPECIAL and r.get("drill_present") is False:
                    state="matched_special"
                else:state="unknown_source_role"
                if first is None:first=_point(f)
        counts[state]+=1;rec["state"]=state;rows.append(rec)
    extras=original-used
    verified=counts["matched_smd"]+counts["matched_special"]
    matched=verified+counts["attribute_conflict"]+counts["unknown_source_role"]
    complete=bool(inventory.get("complete") is True and all(trusted.values()) and not extras
                  and verified==len(records))
    if counts["attribute_conflict"]:
        status=CANDIDATE
    elif complete:status="规则判定符合"
    elif matched:status="已实测·待补证据"
    else:status="待补证据"
    return dict(status=status,total=len(records),verified=verified,matched=matched,counts=dict(counts),
                extra_smd=len(extras),trusted=trusted,complete_cad=inventory.get("complete") is True,
                paste_only=inventory.get("paste_only",0),shared_centers=sum(n>1 for n in locations.values()),
                point=first,records=rows)

def _positive_flash_inventory(layer,side):
    """Independent nominal flash proof. Unresolved DARK regions can add
    copper but cannot erase a declared source pad. Never certify copper
    contours, distances or merged copper from this narrower proof.
    """
    from .dfm_nominal import serious_warnings
    from .gerber import GerberParser
    l=layer.layer
    if (not l or not l.source or l.negative or l.file_polarity!="positive"
            or serious_warnings(l) or l.object_count>60000):
        return False
    fn=l.file_function
    if len(fn)<3 or fn[0]!="copper" or fn[2] not in (("top",) if side=="top" else ("bot","bottom")):
        return False
    objects=l.flashes+l.draws+l.regions
    if not objects or any(o.polarity!="D" for o in objects):
        return False
    if Counter(l.flashes)!=Counter(o for _,o in layer.shapes if isinstance(o,Flash)):
        return False
    try:
        if not l.source.is_file() or l.source.stat().st_size>16*1024*1024:return False
        raw=l.source.read_text(encoding="utf-8-sig")
        parsed=GerberParser().parse(raw,l.source.name,l.source)
        return (not parsed.negative and not serious_warnings(parsed)
            and parsed.file_function==l.file_function and parsed.file_polarity==l.file_polarity
            and parsed.flashes==l.flashes and parsed.draws==l.draws and parsed.regions==l.regions)
    except (ValueError,OSError,ArithmeticError,TypeError,AttributeError):
        return False


def _current_native_inventory(board,inventory):
    # Bind a narrower result to the actual current CAD and board; verify the
    # complete pad record set derives from one of the explicit CAD origins.
    from hashlib import sha256
    from pathlib import Path
    from .dfm_mask_bridge import fingerprint
    from .dfm_kicad_cad import read_kicad,design_smd_inventory
    try:
        binding=inventory["npth_inventory"]
        path=Path(binding["cad_file"])
        key=fingerprint(board)
        if not key or key!=binding["board_key"] or not path.is_file() or path.stat().st_size>12*1024*1024:return False
        if sha256(path.read_bytes()).hexdigest()!=binding["cad_sha"]:return False
        cad=read_kicad(path)
        if sha256(path.read_bytes()).hexdigest()!=binding["cad_sha"]:return False
        for origin in ((0.,0.),cad["aux_origin"]):
            fresh=design_smd_inventory(cad,origin,True)
            if (fresh["complete"] and all(fresh[k]==inventory.get(k) for k in
                 ("enabled","complete","records","paste_only","issues"))):
                return True
    except (OSError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError):
        pass
    return False


def _independent_attributes(snapshot,inventory,a):
    if (not a["complete_cad"] or a["verified"]!=a["total"] or a["extra_smd"]
            or all(a["trusted"].values()) or snapshot.board.preview_only_reason
            or not _current_native_inventory(snapshot.board,inventory)):
        return False
    # Stronger source validation for BOTH surfaces, not only the incomplete
    # surface; one unknown/clear exposure prevents this special conclusion.
    return all(_positive_flash_inventory(snapshot.face(side,"线路"),side) for side in ("top","bottom"))


def native_smd_result(snapshot,inventory):
    a=inspect_native_smd(snapshot,inventory)
    if a is None:return source_smd_summary(snapshot)
    n=a["counts"]
    note=(f"同版CAD铜SMD Pad {a['total']} 个；精确匹配源Gerber {a['matched']} 个，"
          f"原生SMD无钻孔属性并匹配明确源角色 {a['verified']} 个（专用热沉/测试焊盘 {n.get('matched_special',0)}）；"
          f"明确冲突候选 {n.get('attribute_conflict',0)}；源属性未知/未匹配 {n.get('unknown_source_role',0)+n.get('unmatched',0)}；"
          f"额外源SMD/BGA {a['extra_smd']} 个；明确仅锡膏开孔 {a['paste_only']} 个不计铜焊盘；"
          f"同心多引脚位置 {a['shared_centers']} 处仅按独立源身份核属性，不认定电气隔离。"
          f"CAD范围{'完整' if a['complete_cad'] else '不完整'}；严格顶/底铜{'完整' if all(a['trusted'].values()) else '不完整'}。"
          "仅CAD设计属性，不代表实际装配、焊点或成品质量。")
    status=a["status"]
    if status=="已实测·待补证据":
        from .dfm_native_smd_unnumbered import prove_unnumbered_smd
        blank_proof=prove_unnumbered_smd(snapshot,inventory,a)
        if blank_proof:
            n=blank_proof
            detail=(f"同版原生CAD名义SMD {n['total']} 个；{n['numbered']} 个具编号源身份，"
                    f"{n['blank']} 个原文明确空引脚焊盘以同一元件位号、唯一坐标、正曝光SMD角色匹配；"
                    f"按原始CAD正向排除 {len(n['exclusions'])} 个不含SMD的对象。"
                    "仅核对名义SMD Pad属性，不判网络、实际装配、钻孔或成品质量；其他CAD错误继续保留。")
            return Result("规则判定符合",detail,tuple(a["point"]) if a["point"] else None,
                          f"{n['total']}/{n['total']} 个源焊盘","CAD SMD Pad 无 TH/via 属性")
    if status=="已实测·待补证据" and _independent_attributes(snapshot,inventory,a):
        status="规则判定符合"
        note+=(" 独立属性证明：已重新解析并核对当前原生CAD和两面完整源闪焊盘，"
               "两面全部为正曝光，全部源Flash均保留；未能复原的正铜区域只能增加铜，"
               "不能抹除源闪焊盘。仅本条名义SMD Pad属性符合，铜面几何完整性仍未确认。")
    return Result(status,note,tuple(a["point"]) if a["point"] else None,
                  f"{a['matched']}/{a['total']} 个源焊盘","CAD SMD Pad 不含 TH/via 属性")
