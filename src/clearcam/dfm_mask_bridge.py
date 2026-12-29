"""Exact nominal gap of independent, positive-drawn mask openings.
Public supplier reference is not an approved purchase limit or PCB acceptance.
"""
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from shapely.errors import GEOSException
from .dfm_focus import Snapshot
from .dfm_legend_pad import _trust
from .dfm_nominal import serious_warnings
from .copper import _ordered, _shape

REFERENCE_MM=.127 # PCBWay 5 mil other inks, 4 mil green in public tolerances
REFERENCE_URL="https://www.pcbway.com/pcb_prototype/PCB_Manufacturing_tolerances.html"
REFERENCE_SOURCE="公开工艺参考预检"
APPROVED_SOURCE="本地批准阻焊桥"
GUARD=1e-6
MAX_PAIRS=250000

@dataclass(frozen=True)
class Bridge:
    side: str
    layer: str
    primitives: int
    islands: int
    value: float|None
    point: tuple|None

def face_bridge(snap, side):
    g=snap.face(side,"阻焊")
    if not _trust(g,side,"soldermask","negative"):
        raise ValueError("缺少明确完整的同面负极性阻焊开窗")
    l=g.layer
    if serious_warnings(l) or l.negative:
        raise ValueError("阻焊数据异常")
    objects=list(_ordered(l))
    if not objects or len(objects)*(len(objects)-1)//2>MAX_PAIRS:
        raise ValueError("阻焊几何为空或全量检查超出预算")
    if any(o.polarity!="D" for o in objects):
        raise ValueError("含清除曝光，本检查不判定")
    fs=[_shape(o) for o in objects]
    for f in fs:
        if (f.approximate or f.core.is_empty or not f.core.is_valid or
                f.core.geom_type not in ("Point","LineString","Polygon") or
                not isfinite(f.radius) or f.radius<0 or
                any(not isfinite(v) or abs(v)>1e5 for v in f.core.bounds)):
            raise ValueError("开窗非完整精确圆刀/多边形，需进一步复核")
    parent=list(range(len(fs)))
    def root(a):
        while parent[a]!=a:
            parent[a]=parent[parent[a]]
            a=parent[a]
        return a
    near=[]; pairs=[]
    for i,j in combinations(range(len(fs)),2):
        a,b=fs[i],fs[j]
        delta=a.core.distance(b.core)-a.radius-b.radius
        if not isfinite(delta):
            raise ValueError("无效间距")
        if delta < -GUARD:
            parent[root(j)]=root(i)
        elif abs(delta)<=GUARD:
            # Exact polygon overlap has a provable interior witness; contact
            # without interior is not deemed a stable opening merge.
            if (a.radius==b.radius==0 and
                a.core.intersection(b.core).area>GUARD*GUARD and
                a.core.buffer(-GUARD).intersection(b.core.buffer(-GUARD)).area>GUARD*GUARD):
                parent[root(j)]=root(i)
            else:
                near.append((i,j))
        pairs.append((delta,i,j))
    if any(root(i)!=root(j) for i,j in near):
        raise ValueError("临界开窗接触，独立开窗分组不确定")
    islands=len({root(i) for i in range(len(fs))})
    if islands<2:
        return Bridge(side,l.name,len(fs),islands,None,None)
    d,i,j=min((t for t in pairs if root(t[1])!=root(t[2])),default=(float("inf"),0,0))
    if not isfinite(d) or d<=GUARD:
        raise ValueError("无法证明独立开窗净距")
    f=fs[i]
    return Bridge(side,l.name,len(fs),islands,d,(f.point.x,f.point.y))

def inspect(board):
    snap=Snapshot(board)
    if getattr(board,"preview_only_reason",None):
        raise ValueError("仅供预览")
    return [face_bridge(snap,s) for s in ("top","bottom")]

def validate_approved(info):
    if not isinstance(info,dict) or info.get("confirmed") is not True:
        raise ValueError("需确认当前板完整阻焊文件及独立开窗限值")
    v=info.get("min_mm");s=info.get("source")
    if type(v) not in (int,float) or not isfinite(v) or not 0<v<=1000:
        raise ValueError("请输入有效正数毫米限值")
    if not isinstance(s,str) or not s.strip() or len(s.strip())>200 or s.strip() in ("未配置","未知","未确认"):
        raise ValueError("缺少批准依据")
    return float(v),s.strip()

def rows(board,title,approved=None):
    """None means legacy fallback. Explicit limits supersede reference only on approval."""
    try:
        fs=inspect(board)
    except (ValueError,ArithmeticError,GEOSException,TypeError,AttributeError) as ex:
        if approved is None:return None
        return [("待复核","阻焊桥",None,None,"",None,None,"批准的独立开窗净距",str(ex),APPROVED_SOURCE,"当前板",title)]
    source=REFERENCE_SOURCE
    v=REFERENCE_MM
    basis="PCBWay 官方制造公差：绿油4mil、其他油墨5mil；取5mil作普通工艺参考。"+REFERENCE_URL
    if approved is not None:
        try:v,basis=validate_approved(approved)
        except ValueError as ex:return [("待复核","阻焊桥",None,None,"",None,None,"批准的独立开窗净距",str(ex),APPROVED_SOURCE,"当前板",title)]
        source=APPROVED_SOURCE
    a=[f for f in fs if f.value is not None]
    if not a:
        # Neither side has two separate openings. An approved criterion
        # concerns only independent openings, not intended mask on each pad.
        status="不适用" if approved is not None else "待复核"
        return [(status,"阻焊桥",None,v,"",None,None,"独立开窗净距","两面无独立开窗对；不判每个焊盘是否应有阻焊桥。",source,"当前板",title)]
    m=min(a,key=lambda f:f.value)
    lo=m.value-GUARD;hi=m.value+GUARD
    compare="符合" if lo>=v else "不符合" if hi<v else "临界"
    status={"符合":"规则判定符合","不符合":"规则判定不符合","临界":"待复核"}[compare] if approved is not None else ("风险候选" if compare=="不符合" else "已实测·待补证据")
    scope="；".join(f"{f.side} {f.primitives}图元/{f.islands}独立开窗" for f in fs)
    note=f"{scope}。全量解析后区分重叠形成的同一开窗；独立开窗最小净距 {m.value:.6f} mm，保守区间 [{lo:.6f},{hi:.6f}] mm。{('批准规则' if approved is not None else '公开参考预检')}：{compare}，限值 {v:g} mm。依据：{basis}。"
    if approved is None:note+=" 仅参考预检，不代替当前板批准值；未闭环。"
    note+=" 仅比较独立开窗，合并开窗是否适用、单个焊盘是否必须有桥、成品阻焊质量另行评审。"
    return [(status,"阻焊桥",m.value,v,m.layer,*m.point,"独立开窗净距",note,source,"当前板",title)]

def fingerprint(board):
    """Bind approval to the entire original artwork + current nominal geometry.
    Not available for nonfile, oversized, altered/unsupported boards.
    No source paths or raw geometry persisted.
    """
    import hashlib
    from pathlib import Path
    if (getattr(board,"preview_only_reason",None) or not getattr(board,"layers",None)
            or sum(l.object_count for l in board.layers)>60000):
        return None
    h=hashlib.sha256(b"wavecam-bridge-approval-v1")
    def add(value):
        data=value if isinstance(value,bytes) else repr(value).encode("utf-8")
        h.update(len(data).to_bytes(8,"big"));h.update(data)
    total=0
    try:
        add(board.name)
        for l in board.layers:
            if not l.source:return None
            q=Path(l.source)
            if not q.is_file() or q.is_symlink() or getattr(q,"is_junction",lambda:False)():return None
            n=q.stat().st_size;total+=n
            if total>128<<20:return None
            add((l.name,l.kind,l.negative,l.file_polarity,l.file_function,l.object_count))
            add(q.read_bytes())
            # Include parsed object geometry so an in-memory transformed board
            # cannot reuse the same original file fingerprint.
            add(l.native_paint_order or b"")
            for obj in _ordered(l):add(obj)
        return h.hexdigest()
    except (OSError,ValueError,TypeError,AttributeError,OverflowError):return None

def load_saved(board):
    from PySide6.QtCore import QSettings
    import json
    key=fingerprint(board)
    if not key:return None
    try:
        raw=QSettings("WaveCAM","BoardDFMApprovals").value("mask_bridge/"+key,"",type=str)
        info=json.loads(raw)
        validate_approved(info)
        return info
    except (ValueError,TypeError,AttributeError):return None

def save_current(board,info):
    from PySide6.QtCore import QSettings
    import json
    key=fingerprint(board)
    if not key:return False
    q=QSettings("WaveCAM","BoardDFMApprovals")
    k="mask_bridge/"+key
    if info is None:q.remove(k)
    else:
        validate_approved(info)
        q.setValue(k,json.dumps(info,ensure_ascii=False))
    q.sync()
    return q.status()==QSettings.Status.NoError
