"""Independently reconcile declared Gerber X3 pins with attributed copper.

Never guess an identity by nearest geometry, infer a footprint or certify
solderability from a design contact point. Non-unique pins remain evidence gaps.
"""
from collections import defaultdict,Counter
import math
from shapely.geometry import Point as SP
from shapely.errors import GEOSException
from .dfm_nominal import serious_warnings

SIDES={"top":"顶层","bottom":"底层"}
PAD_ROLES={"SMDPAD","BGAPAD","COMPONENTPAD","CONNECTORPAD","CASTELLATEDPAD"}
TOL=0.00001
MARGIN=0.002


def _key(f):
    return (f.component_ref,f.pin_number) if f.component_ref and f.pin_number else None


def _xy(f):
    return (f.center.x,f.center.y)


def _exact_pairs(ss,cc):
    if not cc:return []
    if len(ss)==len(cc)==1:return [(ss[0],cc[0])]
    # A mechanical pin designator may represent several physical pads.
    # Require exact distinct coordinates and an unambiguous injection,
    # never nearest-neighbour matching or first-record selection.
    if len(ss)>64 or len(cc)>64:return None
    chosen=[]; used=set()
    for s in ss:
        hits=[i for i,c in enumerate(cc) if math.dist(_xy(s),_xy(c))<=TOL]
        if len(hits)!=1 or hits[0] in used:return None
        used.add(hits[0]);chosen.append((s,cc[hits[0]]))
    return chosen


def audit_x3_pins(board,indexes=None):
    """Return per-side design pin evidence; no manufacturing acceptance states."""
    from .copper import build_copper
    cache={} if indexes is None else indexes
    components=defaultdict(list)
    for c in board.components:
        if c.placement_source.startswith("gerber-x3:"):
            components[(c.side,c.refdes)].append(c)
    out=[]
    for side,cn in SIDES.items():
        component_layers=[l for l in board.layers if l.file_function[:1]==("component",)
                          and l.file_function[-1] in ({"top"} if side=="top" else {"bot","bottom"})]
        if not component_layers:continue
        d=dict(side=side,component_layers=len(component_layers),source=0,invalid=0,
               ambiguous=0,unmatched=0,extra_copper=0,identity_matched=0,
               center_equal=0,copper_confirmed=0,copper_unconfirmed=0,
               outside_candidate=0,example_missing=[],example_ambiguous=[],
               measurements=[],source_valid=False,copper_valid=False,note="")
        out.append(d)
        if len(component_layers)!=1 or board.preview_only_reason:
            d["note"]="组件图层不唯一或工程几何不完整";continue
        sl=component_layers[0]
        source_all=[f for f in sl.flashes if f.aperture.pad_function=="COMPONENTPIN"]
        d["source"]=len(source_all)
        if sl.negative or serious_warnings(sl) or sl.file_polarity in {"negative","unknown"}:
            d["note"]="组件层极性或解析警告需复核";continue
        src=defaultdict(list)
        for f in source_all:
            key=_key(f)
            if (f.polarity!="D" or not key or len(components.get((side,key[0]),[]))!=1
                    or not all(map(math.isfinite,_xy(f)))):
                d["invalid"]+=1
                continue
            src[key].append(f)
        d["source_valid"]=True
        copper_layers=[l for l in board.layers if l.kind==cn+"线路"]
        if len(copper_layers)!=1:
            d["note"]="同面铜层缺失或不唯一";d["unmatched"]=sum(map(len,src.values()));continue
        cl=copper_layers[0]
        copper=defaultdict(list)
        for f in cl.flashes:
            key=_key(f)
            if f.polarity=="D" and key and f.aperture.pad_function in PAD_ROLES and all(map(math.isfinite,_xy(f))):
                copper[key].append(f)
        d["extra_copper"]=sum(len(fs) for key,fs in copper.items() if key not in src)
        token=id(cl)
        if token not in cache and cl.object_count<=60000:
            cache[token]=build_copper(cl)
        idx=cache.get(token)
        byid=defaultdict(list)
        if idx is not None and not idx.error and not serious_warnings(cl):
            d["copper_valid"]=True
            for f in idx.features:
                if f.flash is not None:byid[id(f.flash)].append(f)
        elif idx is not None and idx.error:
            d["note"]=idx.error[:180]
        for key,ss in src.items():
            cc=copper.get(key,[])
            pairs=_exact_pairs(ss,cc)
            if pairs is None:
                d["ambiguous"]+=len(ss)
                if len(d["example_ambiguous"])<6:d["example_ambiguous"].append(":".join(key))
                continue
            if not pairs:
                d["unmatched"]+=len(ss)
                if len(d["example_missing"])<6:d["example_missing"].append(":".join(key))
                continue
            d["extra_copper"]+=len(cc)-len(pairs)
            for s,c in pairs:
                # Exact identity on the same side. Center offset itself is not
                # failure: a designer may intentionally offset the pad.
                delta=math.dist(_xy(s),_xy(c));d["identity_matched"]+=1
                if delta<=TOL:d["center_equal"]+=1
                result="unconfirmed";features=byid.get(id(c),[])
                if len(features)==1:
                    try:
                        feature=features[0];surface=feature.surface();point=SP(*_xy(s))
                        if surface.is_valid and not surface.is_empty:
                            if surface.covers(point) and surface.boundary.distance(point)>MARGIN:
                                result="contained"
                                d["copper_confirmed"]+=1
                            elif surface.distance(point)>MARGIN:
                                result="outside_candidate"
                                d["outside_candidate"]+=1
                    except (ValueError,ArithmeticError,GEOSException):
                        pass
                if result=="unconfirmed":d["copper_unconfirmed"]+=1
                d["measurements"].append(dict(ref=key[0],pin=key[1],side=side,
                    source_xy=list(_xy(s)),copper_xy=list(_xy(c)),center_delta_mm=delta,copper_state=result))
    return out


def evidence_rows(board,indexes=None):
    rows=[]
    for d in audit_x3_pins(board,indexes):
        uncertain=(d["invalid"]+d["ambiguous"]+d["unmatched"]+d["copper_unconfirmed"]+d["outside_candidate"])
        if not d["source_valid"] or not d["copper_valid"]:
            status="待补证据"
        elif d["outside_candidate"]:
            status="风险候选"
        elif uncertain:
            status="已实测·待补证据"
        else:
            status="资料补充"
        # Positive points are evidence, but they don't establish actual lead
        # outline, selected parts, solder joint or acceptance.
        note=(f"X3 引脚标记 {d['source']}；同面唯一位号/引脚匹配 {d['identity_matched']}，"
              f"中心一致 {d['center_equal']}，点位在唯一剩余铜焊盘内 {d['copper_confirmed']}。"
              f"重复 {d['ambiguous']}，未匹配 {d['unmatched']}，无效身份 {d['invalid']}，"
              f"铜面未确认 {d['copper_unconfirmed']}，点位偏离候选 {d['outside_candidate']}。")
        if d["note"]:note+=d["note"]+"。"
        if d["example_missing"]:note+="未匹配示例："+"、".join(d["example_missing"])+"。"
        if d["example_ambiguous"]:note+="重复示例："+"、".join(d["example_ambiguous"])+"。"
        note+="铜层另外的引脚不视为故障（例如跨层通孔）；本核对不证明实际引脚接触区或焊点质量。"
        bad=next((m for m in d["measurements"] if m["copper_state"]=="outside_candidate"),None)
        x,y=bad["source_xy"] if bad else (None,None)
        rows.append((status,"X3 引脚与铜焊盘核对",None,None,SIDES[d["side"]],x,y,
                    "名义设计数据核对",note,"PCBA 本地","","装配资料"))
    return rows
