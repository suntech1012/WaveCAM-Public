"""Independent nominal same-face SMD/BGA vs through-hole component pad spacing.
X2 AperFunction identifies the narrowly scoped population; no BOM/body/route
or thermal/connector/test-pad role is inferred. Never certify physical wave
soldering clearance from the pad-to-pad metric.
"""
from collections import Counter
from math import isfinite
from shapely import STRtree
from shapely.errors import GEOSException
from .dfm_focus import Snapshot
from .dfm_native_smd import _positive_flash_inventory
from .dfm_legend_pad import _trust
from .dfm_direct_geometry import DirectCheck, PASS, FAIL, UNKNOWN
from .copper import _shape
from .model import Flash

MEASURED="算法已测量"
SMD_ROLES={"SMDPAD","BGAPAD"}
DIP_ROLE="COMPONENTPAD"
TITLES=("SMT/DIP · 明确源焊盘类别",
        "SMT/DIP · 顶面已标记焊盘名义净距",
        "SMT/DIP · 底面已标记焊盘名义净距",
        "SMT/DIP · 波峰焊实装本体与DIP/拖锡焊盘净距")

def row(i,status,meas,detail):
    return DirectCheck(TITLES[i],status,meas,detail)

def role(f):
    return str(f.aperture.pad_function).replace("_","").upper()

def location(f):
    return (f.center.x,f.center.y)

def _known_face(snap,side):
    cu=snap.face(side,"线路")
    l=cu.layer
    if not l:return None
    # Only explicitly X2 copper layers (legacy role guesses cannot establish
    # the X2 identity), and no unsupported clear exposure. The independent
    # positive-flash proof also works with unresolved positive copper regions.
    f=l.file_function
    if not f or f[0]!="copper" or f[-1] not in (("top",) if side=="top" else ("bot","bottom")):
        return None
    objs=l.flashes+l.draws+l.regions
    if any(o.polarity!="D" for o in objs):return None
    if not (_trust(cu,side,"copper","positive") or _positive_flash_inventory(cu,side)):
        return None
    # All attributed nominal flashes must be present, unaltered and valid.
    declared=[o for o in l.flashes if role(o) in SMD_ROLES|{DIP_ROLE}]
    retained=[(g,o) for g,o in cu.shapes if isinstance(o,Flash) and role(o) in SMD_ROLES|{DIP_ROLE}]
    if Counter(declared)!=Counter(o for _,o in retained):return None
    # Avoid silently collapsing multiple source objects sharing a center.
    # Keep distinct instances; actual contact makes a nominal zero gap.
    out={"smt":[],"dip":[],"excluded":len(l.flashes)-len(declared)}
    for g,o in retained:
        feature=_shape(o);nominal=feature.surface()
        if not g.equals(nominal) or not g.is_valid or g.is_empty:return None
        err=.001 if feature.approximate else .0001 if feature.radius else 0.
        rec=(g,o,err)
        out["smt" if role(o) in SMD_ROLES else "dip"].append(rec)
    return out

def _pair_row(i,face):
    if face is None:return row(i,UNKNOWN,"—","缺明确且保留的同面正曝光铜焊盘源。")
    a,b=face["smt"],face["dip"]
    prefix=f"SMT {len(a)} / DIP {len(b)} 个"
    if not a or not b:
        return row(i,UNKNOWN,prefix,"缺其中一类明确源焊盘；不得推断实际不适用。")
    tree=STRtree([v[0] for v in b])
    # Global closest with conservative geometry guard; if any pair robustly
    # overlaps, it is a design-source witness, not a soldering defect.
    guard=max(v[2] for v in a)+max(v[2] for v in b)+1e-7
    best=None;bad=None;checks=0
    for g,o,e in a:
        j=int(tree.nearest(g));h,p,he=b[j];d=g.distance(h)
        if not isfinite(d):raise ValueError("非有限净距")
        if best is None or d<best[0]:best=(d,o,p)
        if d<=guard:
            for j in tree.query(g,predicate="dwithin",distance=guard):
                checks+=1
                if checks>300000:raise ValueError("候选过多")
                h,p,he=b[int(j)]
                if g.buffer(-guard).intersection(h.buffer(-guard)).area>1e-9:
                    bad=(o,p);break
        if bad:break
    def label(o):
        x,y=location(o)
        return f"{o.component_ref or '?'}:{o.pin_number or '?'} ({x:.5f},{y:.5f})"
    if bad:
        return row(i,FAIL,prefix+"；存在稳健名义重叠",
                   f"{label(bad[0])} / {label(bad[1])}；仅标记焊盘重叠，需核对设计例外。")
    d,o,p=best
    state=PASS if d>guard else UNKNOWN
    return row(i,state,prefix+f"；最小 {d:.6f} mm",
               f"{label(o)} / {label(p)}；保护±{guard:.6f} mm。"
               "仅SMD/BGA与ComponentPad源闪焊盘名义相离，未含未标记/热沉/测试/连接器等专用类；不代表工艺限值达标。")

def smt_dip_review(board):
    if not getattr(board,"layers",None) or getattr(board,"preview_only_reason",None):
        return [row(i,UNKNOWN,"—","仅预览或无制造数据") for i in range(4)]
    try:
        s=Snapshot(board);faces=[_known_face(s,k) for k in ("top","bottom")]
        details="；".join(f"{side}: SMT {len(v['smt'])} / DIP {len(v['dip'])} / 其他 {v['excluded']}"
                         for side,v in zip(("TOP","BOTTOM"),faces) if v is not None)
        n=sum(len(v["smt"])+len(v["dip"]) for v in faces if v is not None)
        return [row(0,MEASURED if n else UNKNOWN,details or "无明确属性",
                    "Gerber X2明确AperFunction；ComponentPad为通孔器件焊盘；没有把普通圆孔、锡膏或未知铜图形猜作器件。"),
                _pair_row(1,faces[0]),_pair_row(2,faces[1]),
                row(3,UNKNOWN,"需实际器件与工艺证据",
                    "需同版BOM/CPL、本体外形/高度、实际焊接面、DIP与拖锡焊盘和适用限值。焊盘净距不是本体净距。")]
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return [row(i,UNKNOWN,"—","源几何无法完整核实，未强制判定") for i in range(4)]
