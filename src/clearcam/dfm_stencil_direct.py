"""Independent stencil geometry with user-approved, current-board parameters."""
from math import isfinite,pi
from shapely import STRtree
from shapely.errors import GEOSException
from .dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN,NA,_opens
from .dfm_focus import Snapshot,_min_pairs
from .dfm_legend_pad import _trust
from .model import Flash
from .dfm_mask_bridge import fingerprint

MEASURED="算法已测量"
def num(v):return type(v) in (int,float) and isfinite(v) and v>0
def validate(board,info):
    if not info or info.get("confirmed") is not True or info.get("uniform") is not True:
        raise ValueError("未确认当前板双面钢网均匀厚度与适用范围")
    if not info.get("board_key") or info["board_key"]!=fingerprint(board):
        raise ValueError("钢网参数与当前制造源不一致")
    if not isinstance(info.get("source"),str) or not info["source"].strip():
        raise ValueError("缺批准文件/版本")
    for k,maxv in (("thickness_mm",1),("area_ratio_min",5),("web_min_mm",20)):
        if not num(info.get(k)) or info[k]>maxv:raise ValueError("参数非合理正数；请核对毫米/无量纲单位")
    return info

def _analytic(o):
    a=o.aperture
    if o.polarity!="D" or a.hole or a.macro_geometry or a.macro_name or a.macro_parameters:return None
    x,y=a.size_x,a.size_y_or_x
    if not num(x) or not num(y):return None
    if a.shape.upper()=="C":return (pi*x*x/4)/(pi*x)
    if a.shape.upper()=="R":return x*y/(2*(x+y))
    if a.shape.upper()=="O":
        short,long=sorted((x,y));return ((long-short)*short+pi*short**2/4)/(2*(long-short)+pi*short)
    return None

def _ratio_length(region,paste,tree):
    """Exact A/P for verified plain isolated flashes or non-approximated polygons."""
    ids=tree.query(region,predicate="intersects")
    if len(ids)==1:
        g,o=paste.shapes[int(ids[0])]
        if isinstance(o,Flash) and region.equals(g):
            v=_analytic(o)
            if v is not None:return v,True
    return region.area/region.length,paste.approximation_mm==0

def stencil_review(board,info=None):
    rows=[]
    try:lim=validate(board,info)
    except (ValueError,TypeError,KeyError):lim=None
    if not getattr(board,"layers",None) or getattr(board,"preview_only_reason",None):return []
    s=Snapshot(board)
    for side,name in (("top","顶面"),("bottom","底面")):
        titles=[f"钢网 · {name}最小连通开孔面积比",f"钢网 · {name}独立连通开孔最小净距"]
        p=s.face(side,"钢网")
        def r(i,state,m,detail):return DirectCheck(titles[i],state,m,detail)
        if p.layer is None and side in board.explicit_empty_paste:
            rows.extend(r(i,NA,"源明确空钢网","仅声明名义钢网无开孔，不判实际工艺路线。") for i in range(2));continue
        if not _trust(p,side,"paste","positive"):
            rows.extend(r(i,UNKNOWN,"—","缺完整明确正曝光钢网。") for i in range(2));continue
        try:
            opened=_opens(p)
            if len(opened)>20000:raise ValueError("开孔超限")
            tree=STRtree([g for g,_ in p.shapes])
            values=[_ratio_length(o,p,tree) for o in opened]
            if not all(num(v) for v,_ in values):raise ValueError("面积周长无效")
            m=min(v for v,_ in values);n=sum(ok for _,ok in values)
            prefix=f"{len(values)} 孔；最小A/P {m:.6f} mm；解析精确 {n}/{len(values)}"
            if lim:
                thick=lim["thickness_mm"];target=lim["area_ratio_min"];ratio=m/thick
                exact=[v/thick for v,ok in values if ok]
                state=FAIL if any(v<target-1e-8 for v in exact) else PASS if len(exact)==len(values) and all(v>=target+1e-8 for v in exact) else UNKNOWN
                detail=f"当前板批准厚度 {thick:g} mm，面积比≥{target:g}；复杂近似边缘不强制判定。非实际锡膏释放率。"
                rows.append(r(0,state,prefix+f"；面积比 {ratio:.6f}",detail))
            else:
                rows.append(r(0,MEASURED,prefix,"A/P是面积除以周长，实际面积比=A/(P×钢网厚度)。缺批准厚度、限值，未判符合。"))
            pair=_min_pairs([(g,i) for i,g in enumerate(opened)])
            if pair is None:
                rows.append(r(1,NA if len(opened)==1 else UNKNOWN,f"{len(opened)} 个连通开孔",
                              "仅一个连通开孔，无独立开孔对；不推断合并开孔合理。" if len(opened)==1 else "存在多孔但未可靠取得净距，不判不适用。"));continue
            d=pair[0];guard=2*p.approximation_mm+1e-7
            state=MEASURED
            if lim:
                target=lim["web_min_mm"]
                state=FAIL if d+guard<target else PASS if d-guard>=target else UNKNOWN
            detail=f"名义连通开孔最短净距；几何保护±{guard:.6f} mm。"
            detail+=f"批准最小净距≥{lim['web_min_mm']:g} mm。" if lim else "缺批准最小净距阈值。"
            detail+="不判钢网强度或各个合并开孔的工艺合理性。"
            rows.append(r(1,state,f"{len(opened)} 孔；最小 {d:.6f} mm",detail))
        except (ValueError,ArithmeticError,TypeError,KeyError,GEOSException):
            rows.extend(r(i,UNKNOWN,"—","钢网轮廓/几何预算不足，未强制判定。") for i in range(len(rows)%2,2))
    return rows
