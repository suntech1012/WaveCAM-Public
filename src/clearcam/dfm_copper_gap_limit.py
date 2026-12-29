"""Conservative connected copper island clearance for two-face Gerber artwork.
Exact polygon clipping only; bounded connected arc pen proof; independent
loaded islands, not a netlist, electrical safety or physical fabrication.
"""
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from shapely.errors import GEOSException
from .copper import _ordered,_shape,build_copper
from .dfm_focus import Snapshot
from .dfm_legend_pad import _trust
from .dfm_nominal import serious_warnings
from .model import Draw
from .dfm_mask_bridge import fingerprint

GUARD=1e-6
ARC_BOUND=.001  # documented _shape centerline error budget
MAX_PAIRS=250000
REFERENCE_MM=.2032 # PCBWay outer 70um ordinary 8 mil spacing
REFERENCE_SOURCE="公开铜净距参考预检"
APPROVED_SOURCE="本地批准铜净距"
REFERENCE_URL="https://www.pcbway.com/capabilities.html"

@dataclass(frozen=True)
class Gap:
    layer:str
    groups:int
    lower:float|None=None
    upper:float|None=None
    nominal:float|None=None
    xy:tuple|None=None

def _guard_feature(f,allow_arc):
    if (f.approximate and not allow_arc or f.core.is_empty or not f.core.is_valid
            or f.core.geom_type not in ("Point","LineString","Polygon","MultiPolygon")
            or not isfinite(f.radius) or f.radius<0
            or any(not isfinite(v) or abs(v)>1e5 for v in f.core.bounds)):
        raise ValueError("图元缺少连通/精确误差界")

def _clipping_safe(layer):
    items=[(i,o,_shape(o)) for i,o in enumerate(_ordered(layer))]
    clear=[]
    for i,o,f in items:
        if o.polarity not in ("D","C"):raise ValueError("未知光绘极性")
        _guard_feature(f,isinstance(o,Draw) and o.arc and o.polarity=="D")
        if o.polarity=="C":
            if f.approximate or f.radius or f.core.geom_type not in ("Polygon","MultiPolygon"):
                raise ValueError("清除曝光不是精确多边形")
            if f.core.minimum_clearance<=10*GUARD:raise ValueError("清除曝光临界几何")
            clear.append((i,f))
    # A later clear is safe only if every affected source is exact
    # polygonal (no circle or approximated arc clipping); validate each
    # exact intermediate residual independently before using build_copper.
    if len(items)*len(clear)>MAX_PAIRS:raise ValueError("清除检查超出预算")
    for i,o,f in items:
        if o.polarity!="D":continue
        s=None
        for j,c in clear:
            if j<=i:continue
            err=ARC_BOUND if f.approximate else 0.
            if f.core.distance(c.core)>f.radius+err+GUARD:continue
            if f.radius or f.approximate or f.core.geom_type not in ("Polygon","MultiPolygon"):
                raise ValueError("清除接近/裁剪非精确多边形，未证拓扑")
            if f.core.minimum_clearance<=10*GUARD:raise ValueError("被裁剪源临界几何")
            if s is None:s=f.core
            if s.is_empty:break
            if not s.intersects(c.core):
                if s.distance(c.core)<=GUARD:raise ValueError("清除临界接触")
                continue
            if s.intersection(c.core).area<=GUARD*GUARD:
                raise ValueError("清除仅临界相接")
            s=s.difference(c.core)
            if not s.is_empty and (not s.is_valid or s.geom_type not in ("Polygon","MultiPolygon")
                                   or s.minimum_clearance<=10*GUARD):
                raise ValueError("精确裁剪结果临界/无效")
    return build_copper(layer)

def face_gap(layer):
    if layer.negative or serious_warnings(layer) or layer.file_polarity!="positive":
        raise ValueError("铜层极性或解析未知")
    idx=_clipping_safe(layer)
    if idx.error or not idx.features:raise ValueError(idx.error or "铜面为空")
    fs=idx.features;n=len(fs)
    if n*(n-1)//2>MAX_PAIRS:raise ValueError("全量铜对检查超出预算")
    for f in fs:
        _guard_feature(f,True)
        if f.core.geom_type=="MultiPolygon":raise ValueError("独立面未分解")
    parent=list(range(n))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    ambiguous=[];pairs=[]
    for i,j in combinations(range(n),2):
        a,b=fs[i],fs[j]
        d=a.core.distance(b.core)-a.radius-b.radius
        if not isfinite(d):raise ValueError("铜间距无效")
        e=GUARD+ARC_BOUND*(int(a.approximate)+int(b.approximate))
        if d < -e:
            parent[root(j)]=root(i)
        elif (a.radius==b.radius==0 and not a.approximate and not b.approximate and
              d<=GUARD and a.core.buffer(-GUARD).intersection(b.core.buffer(-GUARD)).area>GUARD**2):
            parent[root(j)]=root(i)
        elif d<=e:ambiguous.append((i,j))
        pairs.append((i,j,d,e))
    if any(root(i)!=root(j) for i,j in ambiguous):
        raise ValueError("存在未证跨独立铜分量的临界连接")
    groups=len({root(i) for i in range(n)})
    if groups<2:return Gap(layer.name,groups)
    by=[(d-e,d+e,d,i,j) for i,j,d,e in pairs if root(i)!=root(j)]
    lo,_,_,i,_=min(by)
    hi=min(p[1] for p in by);nom=min(p[2] for p in by)
    if lo<=0:raise ValueError("独立铜面的保守分离未证")
    point=fs[i].point
    return Gap(layer.name,groups,lo,hi,nom,(point.x,point.y))

def inspect(board):
    if getattr(board,"preview_only_reason",None):raise ValueError("仅预览")
    # Initial strict release restricted to the two loaded outer faces;
    # user confirmation still required that all relevant copper is loaded.
    layers=[l for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路")]
    if len(layers)!=2:raise ValueError("此严格算法只支持两面外层铜")
    snap=Snapshot(board);out=[]
    for side in ("top","bottom"):
        g=snap.face(side,"线路")
        if not _trust(g,side,"copper","positive"):raise ValueError("两面来源/极性/解析不完整")
        out.append(face_gap(g.layer))
    return out

def validate(info):
    if not isinstance(info,dict) or info.get("confirmed") is not True or info.get("all_layers") is not True:
        raise ValueError("需确认当前板所有相关铜层及独立铜面限值")
    v=info.get("min_mm");s=info.get("source")
    if type(v) not in (int,float) or not isfinite(v) or not 0<v<=1000:
        raise ValueError("请输入有效正数毫米限值")
    if not isinstance(s,str) or not s.strip() or len(s.strip())>200 or s.strip() in ("未配置","未知","未确认"):
        raise ValueError("缺少批准依据")
    return float(v),s.strip()

def rows(board,title,approved=None):
    try:fs=inspect(board)
    except (ValueError,ArithmeticError,TypeError,GEOSException,AttributeError) as exc:
        if approved is None:return None
        return [("待复核","同层铜净距",None,None,"",None,None,"批准独立铜面净距",str(exc),APPROVED_SOURCE,"当前板",title)]
    v=REFERENCE_MM;source=REFERENCE_SOURCE
    basis="PCBWay公开制造能力，70μm外层铜普通8mil间距；这里仅作几何设计参考，不推定当前铜厚。"+REFERENCE_URL
    if approved is not None:
        try:v,basis=validate(approved)
        except ValueError as exc:return [("待复核","同层铜净距",None,None,"",None,None,"批准独立铜面净距",str(exc),APPROVED_SOURCE,"当前板",title)]
        source=APPROVED_SOURCE
    measured=[f for f in fs if f.lower is not None]
    if not measured:
        return [("不适用" if approved is not None else "待复核","同层铜净距",None,v,"",None,None,"独立铜面净距","两面各只有一个独立铜面；不判断异网短路。",source,"当前板",title)]
    m=min(measured,key=lambda f:f.lower)
    lo=m.lower;hi=min(f.upper for f in measured);nom=min(f.nominal for f in measured)
    compare="符合" if lo>=v else "不符合" if hi<v else "临界"
    status={"符合":"规则判定符合","不符合":"规则判定不符合","临界":"待复核"}[compare] if approved is not None else ("风险候选" if compare=="不符合" else "已实测·待补证据")
    note="；".join(f"{f.layer} {f.groups}个独立铜面" for f in fs)
    note+=f"；光绘顺序、精确多边形裁剪及圆弧误差界核验；最小名义 {nom:.6f} mm，保守 [{lo:.6f},{hi:.6f}] mm。{('批准规则' if approved is not None else '公开参考预检')}：{compare}，限值 {v:g} mm。依据：{basis}。"
    if approved is None:note+=" 未批准当前板限值，正式评审未闭环。"
    note+=" 仅同层独立铜面几何，不判相连铜内的异网短路、电气间隙或成品质量。"
    return [(status,"同层铜净距",nom,v,m.layer,*m.xy,"独立铜面净距",note,source,"当前板",title)]

def load_saved(board):
    from PySide6.QtCore import QSettings
    import json
    key=fingerprint(board)
    if not key:return None
    try:
        info=json.loads(QSettings("WaveCAM","BoardDFMApprovals").value("copper_gap/"+key,"",type=str));validate(info);return info
    except (ValueError,TypeError,AttributeError):return None

def save_current(board,info):
    from PySide6.QtCore import QSettings
    import json
    key=fingerprint(board)
    if not key:return False
    q=QSettings("WaveCAM","BoardDFMApprovals");k="copper_gap/"+key
    if info is None:q.remove(k)
    else:validate(info);q.setValue(k,json.dumps(info,ensure_ascii=False))
    q.sync();return q.status()==QSettings.Status.NoError
