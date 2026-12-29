"""Named native-CAD test points or explicit X2 TestPad, not ordinary round pads."""
from collections import Counter
from math import dist,isfinite
import re
from shapely import Point,union_all
from shapely.errors import GEOSException
from .dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN
from .dfm_focus import Snapshot,_min_pairs
from .dfm_legend_pad import _trust,_role
from .dfm_native_smd import _positive_flash_inventory
from .dfm_cad_pad_envelope import bound_design
from .dfm_kicad_cad import _fields,_footprint,_global
from .dfm_pad_edge import boundary_kind
from .dfm_mark_direct import source_circle
from .dfm_nominal import ARC_ERROR
from .model import Flash
from .copper import _shape

MEASURED="算法已测量"
TITLES=("ICT · 明确测试点与源铜焊盘关联", "ICT · 已明确测试点有同面露铜接触",
        "ICT · 圆形测试点名义直径", "ICT · 已明确测试点同面最小中心间距",
        "ICT · 已明确测试点至生产板边净距", "ICT · 探针可达性、强弱电分类及测试覆盖")
def row(i,status,value,detail):return DirectCheck(TITLES[i],status,value,detail)
def unknown(detail):return [row(i,UNKNOWN,"—",detail) for i in range(len(TITLES))]
def num(v):return type(v) in (int,float) and isfinite(v) and v>0
def pos(o):return o.center.x,o.center.y

def _native(board,inv):
    if not inv or inv.get("enabled") is not True:return []
    root,origin=bound_design(board,inv)
    parts=[_footprint(n) for n in _fields(root,"footprint")]
    if len({c["ref"] for c in parts})!=len(parts):raise ValueError("CAD位号重复")
    out=[]
    for c in parts:
        # Positive source semantics: a TP reference alone is insufficient.
        name=c["footprint"].rsplit(":",1)[-1]
        if not re.fullmatch(r"TP[0-9]+",c["ref"],re.I) or not re.match(r"^TestPoint(?:$|[_-])",name,re.I):continue
        if "dnp" in c["attributes"]:continue
        ps=[p for p in c["pads"] if p["kind"]=="smd" and not p["drill_present"]
            and p["pin"] and (("F.Cu" if c["side"]=="top" else "B.Cu") in p["layers"])]
        if len(ps)!=1 or len(c["pads"])!=1:raise ValueError("多焊盘测试封装未确认")
        q=ps[0];out.append((c["side"],c["ref"],q["pin"],_global(c,q,origin),q))
    return out

def ict_review(board,profile=None,inv=None,evidence=None):
    ev=evidence or {}
    if not getattr(board,"layers",None) or getattr(board,"preview_only_reason",None) or ev.get("stale") or ev.get("conflict"):
        return unknown("仅预览、缺制造数据或资料失效")
    if inv and inv.get("enabled") is not True:inv=None
    try:
        rev=(board.reported_job or {}).get("revision")
        if rev and any(ev.get(k,rev)!=rev for k in ("board_revision","cad_workbook_revision")):
            return unknown("资料版本冲突")
        s=Snapshot(board);native=_native(board,inv)
        known={};found={};unverified=0;trusted={}
        for side in ("top","bottom"):
            cu=s.face(side,"线路")
            trusted[side]=_trust(cu,side,"copper","positive") or _positive_flash_inventory(cu,side)
            if cu.layer:
                for o in cu.layer.flashes:
                    if _role(o)=="TESTPAD":
                        key=(side,pos(o))
                        if key in known:return unknown("重复明确TestPad坐标")
                        known[key]=("X2 TestPad",None)
        for side,ref,pin,xy,pad in native:
            key=(side,tuple(xy))
            near=[k for k in known if k[0]==side and dist(k[1],key[1])<=.002]
            if len(near)>1 or (near and known[near[0]][1] is not None):return unknown("重复或歧义测试点坐标")
            if near:del known[near[0]]
            known[key]=(ref,(pin,pad))
        for (side,pt),(origin,n) in known.items():
            cu=s.face(side,"线路")
            if not trusted[side]:continue
            hits=[(g,o) for g,o in cu.shapes if isinstance(o,Flash) and dist(pos(o),pt)<=.002
                  and o.polarity=="D" and g.equals(_shape(o).surface())
                  and g.covers(Point(*pos(o)))]
            if n:
                pin,pad=n
                hits=[(g,o) for g,o in hits if o.component_ref==origin and o.pin_number==pin
                      and _role(o) in ("SMDPAD","TESTPAD","BGAPAD")]
            else:hits=[(g,o) for g,o in hits if _role(o)=="TESTPAD"]
            if len(hits)!=1:continue
            g,o=hits[0];key=(side,pos(o))
            if key in found:return unknown("源测试点被多次匹配")
            if n and n[1]["shape"]=="circle":
                size=n[1]["size_mm"]
                if not source_circle(g,o,pos(o)) or max(abs(float(d)-o.aperture.size_x) for d in size)>.002:
                    continue
            found[key]=(g,o,origin)
        n=len(known);ok=len(found)
        if not n:return unknown("无明确X2 TestPad或同版CAD TestPoint封装；不按圆焊盘推断无测试点")
        out=[row(0,MEASURED if ok==n else UNKNOWN,f"{ok}/{n} 个明确测试点",
                 "X2属性或同版CAD明示TestPoint封装、TP位号及源引脚/同面坐标匹配；只核当前明确范围。")]
        exposures=[];no_contact=[];diam=[];edges=[]
        _,strict=boundary_kind(s);gap_guard=0.004001
        t=(profile or {}).get("values",{});src=(profile or {}).get("source")
        pitch_lim=t.get("ict_pitch_mm") if isinstance(src,str) and src.strip() else None
        edge_lim=t.get("ict_edge_mm") if isinstance(src,str) and src.strip() else None
        edge_guard=ARC_ERROR+.002
        for side in ("top","bottom"):
            cu=s.face(side,"线路");ma=s.face(side,"阻焊")
            mask=union_all([g for g,_ in ma.shapes]) if _trust(ma,side,"soldermask","negative") else None
            for (face,pt),(g,o,ref) in found.items():
                if face!=side:continue
                if mask is not None:
                    guard=max(.0001,2*(cu.approximation_mm+ma.approximation_mm)+1e-7)
                    contact=g.buffer(-guard).intersection(mask.buffer(-guard)).area
                    if contact>1e-9:exposures.append(contact)
                    elif g.buffer(guard).intersection(mask.buffer(guard)).area<=1e-9:no_contact.append(ref)
                if source_circle(g,o,pt):diam.append(o.aperture.size_x)
                if strict and s.profile.covers(g):
                    edges.append(g.distance(s.profile.boundary))
        out.append(row(1,FAIL if no_contact else PASS if n==ok==len(exposures) else UNKNOWN,
                       f"{len(exposures)}/{n} 露铜接触；{len(no_contact)} 无接触",
                       "保守几何误差后仍有面积交叠；不代表探针实际接触面积、治具可达或测试可靠性。"))
        out.append(row(2,MEASURED if len(diam)==n else UNKNOWN,
                       f"{len(diam)}/{n} 圆；"+(f"{min(diam):.6f}–{max(diam):.6f} mm" if diam else "未测"),
                       "弱电/强电/电源分类缺失时不套用尺寸限值；只测名义铜圆。"))
        ps=[]
        for side in ("top","bottom"):
            group=[(Point(*p),v) for (face,p),v in found.items() if face==side]
            m=_min_pairs(group)
            if m:ps.append(m[0])
        d=min(ps,default=None)
        status=UNKNOWN
        if d is not None:
            if num(pitch_lim) and d+gap_guard<pitch_lim:status=FAIL
            elif n==ok and num(pitch_lim) and d-gap_guard>=pitch_lim:status=PASS
            elif n==ok and not num(pitch_lim):status=MEASURED
        out.append(row(3,status,f"最小 {d:.6f} mm" if d is not None else "未测",
                       ("批准限值≥"+str(pitch_lim)+" mm；" if num(pitch_lim) else "缺批准中心距阈值；")
                       +"只核已明确同面测试点，计入坐标误差，不代表完整测试方案。"))
        d=min(edges,default=None);status=UNKNOWN
        if d is not None:
            if num(edge_lim) and d+edge_guard<edge_lim:status=FAIL
            elif n==ok==len(edges) and num(edge_lim) and d-edge_guard>=edge_lim:status=PASS
            elif n==ok==len(edges) and not num(edge_lim):status=MEASURED
        out.append(row(4,status,f"最小 {d:.6f} mm" if d is not None else "无可信生产Profile",
                       "需同版闭合生产板框，按实际测试铜形状边缘测量；不从KeepOut猜测。"))
        out.append(row(5,UNKNOWN,"需工艺资料","实际探针、夹具、器件高度、测试点网络及强弱电分类仍需对应证据。"))
        return out
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return unknown("测试点身份、CAD绑定或几何证据无法完整核实")
