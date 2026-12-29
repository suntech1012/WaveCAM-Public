"""Board-session approved nominal mechanical drill clearance, never IPC acceptance."""
from itertools import combinations
from math import isfinite

SOURCE="本地批准孔间距"
GUARD_MM=0.000001


def validate_limit(info):
    if not isinstance(info,dict) or info.get("confirmed") is not True or info.get("all_pairs") is not True:
        raise ValueError("须确认同版全部相关通孔与统一批准限值")
    n=info.get("min_mm");s=info.get("source")
    if type(n) not in (int,float) or not isfinite(n) or not 0<n<=1000:
        raise ValueError("批准净距必须为正数毫米值")
    if not isinstance(s,str) or not 0<len(s.strip())<=200 or s.strip() in ("未配置","未确认","未知"):
        raise ValueError("须填写批准文件及版本/条款")
    return float(n),s.strip()


def approved_hole_gap_rows(board,info,title):
    from .dfm import collect,nearby,clearance
    from .dfm_drill_report import review_drills
    from .dfm_nominal import serious_warnings
    from .model import Point
    try:limit,source=validate_limit(info)
    except (ValueError,TypeError):
        return [("待复核","孔间净距",None,None,"",None,None,"批准孔间净距","限值或适用性未确认",SOURCE,"",title)]
    clause="批准孔间净距（设计名义）"
    def row(status,note,value=None,layer="",point=None):
        return [(status,"孔间净距",value,limit,layer,point.x if point else None,point.y if point else None,clause,note+"；依据："+source,SOURCE,"同版本会话确认",title)]
    if getattr(board,"preview_only_reason",None):return row("待复核","仅预览，无法验证完整钻孔")
    try:
        original=[l for l in board.layers if l.kind=="钻孔"]
        if not original or any(serious_warnings(l) or l.negative or l.file_polarity not in ("","positive") or l.regions for l in original):
            raise ValueError("钻孔层警告、极性或图形不完整")
        drills=review_drills(board)
        h=collect(drills)
        if len(h)!=sum(len(l.flashes)+len(l.draws) for l in original):raise ValueError("源钻孔图元数量不一致")
        if any(max(abs(v) for v in x.bounds)>1e5 for x in h):raise ValueError("坐标超出名义净距数值验证范围")
        if len(h)<2:return row("不适用","当前已确认完整通孔范围只有一个孔，无孔对")
        def exact_pair(a,b):
            r=clearance(a.feature,b.feature)
            if r.get("exact") is not True or not isfinite(r["distance"]):raise ValueError("孔轮廓非解析精确距离")
            return a,b,r["distance"]
        if len(h)<=256:
            a,b,d=min((exact_pair(i,j) for i,j in combinations(h,2)),key=lambda r:r[2])
        else:
            order=sorted(h,key=lambda x:x.hole.center)
            bound=min(exact_pair(i,j)[2] for i,j in zip(order,order[1:]))
            a,b,d=min(nearby(h,bound+GUARD_MM),key=lambda r:r[2])
        lower=max(0.,d-GUARD_MM);upper=d+GUARD_MM
        status="规则判定符合" if lower>=limit else "规则判定不符合" if upper<limit else "待复核"
        if not isfinite(d):raise ValueError("名义净距无效")
        details=f"全部 {len(h)} 个已确认相关通孔；最小边缘净距 {d:.6f} mm；数值保守区间 [{lower:.6f}, {upper:.6f}] mm；统一批准限值 {limit:g} mm；另一孔 {b.layer} ({b.hole.x:.6f}, {b.hole.y:.6f})。仅名义设计，非成品钻孔公差验收。"
        return row(status,details,d,a.layer,Point(a.hole.x,a.hole.y))
    except (ValueError,ArithmeticError,TypeError,KeyError) as e:return row("待复核",f"完整孔对净距未证实：{e}")
