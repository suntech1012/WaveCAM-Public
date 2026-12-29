"""Independent design-geometry verdicts; never certify the parent manufacturing rule."""
from dataclasses import dataclass
from math import isfinite
from shapely import union_all
from shapely.errors import GEOSException
from .dfm_focus import Snapshot
from .dfm_legend_pad import _trust
from .dfm_drill_report import review_drills
from .dfm import collect, nearby, HoleContact, clearance
from .copper import _shape

PASS, FAIL, UNKNOWN, NA = "设计几何符合", "设计几何异常", "待补证据", "不适用"

@dataclass(frozen=True)
class DirectCheck:
    title: str
    status: str
    measured: str
    detail: str

TITLE_HOLES="圆孔/槽孔名义轮廓互不接触"
TITLE_PASTE="每个锡膏开口与同面露铜有交叠"
TITLE_DRILL="锡膏开口与钻孔名义轮廓互不接触"
TITLE_WHOLE_PAD="已识别锡膏对应完整CAD焊盘与钻孔分离"

def _unknown(title, reason):
    return DirectCheck(title,UNKNOWN,"—",reason)

def _drills(board):
    layers=review_drills(board)
    try:
        holes=collect(layers)
        if len(holes)<2:
            q=DirectCheck(TITLE_HOLES,NA,str(len(holes))+" 个孔","仅一个明确名义孔，无孔对。")
        else:
            order=sorted(holes,key=lambda h:h.hole.center)
            bound=min(clearance(a.feature,b.feature)["distance"] for a,b in zip(order,order[1:]))
            a,b,gap=min(nearby(holes,bound),key=lambda row:row[2])
            if not isfinite(gap) or gap<=1e-9:raise ValueError("净距不明确")
            q=DirectCheck(TITLE_HOLES,PASS,f"{len(holes)} 孔；最小净距 {gap:.6f} mm", "全部已载入明确通孔轮廓无接触；不判成品孔间最小工艺净距或钻孔公差。")
    except HoleContact as e:
        return DirectCheck(TITLE_HOLES,FAIL,"存在接触/重叠",str(e)+"；需区分重复钻孔、设计槽或实际异常。"),None,None
    except (ValueError,ArithmeticError,TypeError,GEOSException) as e:
        return _unknown(TITLE_HOLES,str(e)),None,None
    try:
        features=[_shape(o) for l in layers for o in l.flashes+l.draws]
        surfaces=[f.surface() for f in features]
        if not surfaces or len(surfaces)!=len(holes) or any(g.is_empty or not g.is_valid for g in surfaces):raise ValueError()
        err=max((.001 if f.approximate else .0001 if f.radius else 0 for f in features),default=0.)
        return q,union_all(surfaces),err
    except (ValueError,ArithmeticError,TypeError,GEOSException):
        return q,None,None

def _opens(paste):
    surf=union_all([g for g,_ in paste.shapes]); opened=[surf] if surf.geom_type=="Polygon" else list(getattr(surf,"geoms",()))
    if not opened or any(g.geom_type!="Polygon" or not g.is_valid or g.area<=0 for g in opened):raise ValueError("钢网开口几何不完整")
    return opened

def direct_review(board):
    if not getattr(board,"layers",None) or getattr(board,"preview_only_reason",None):
        return [_unknown(t,"仅预览，无法判定") for t in (TITLE_HOLES,TITLE_PASTE,TITLE_DRILL,TITLE_WHOLE_PAD)]
    drill,drill_geom,drill_err=_drills(board)
    snap=Snapshot(board); absent=[]; nominal=0; contact=[]; failed=[]; uncertain=[]; gaprows=[]; cross=[]; gaps_unknown=[]
    for side in ("top","bottom"):
        paste=snap.face(side,"钢网")
        if paste.layer is None and side in board.explicit_empty_paste:
            continue
        if not _trust(paste,side,"paste","positive"):
            absent.append(side);continue
        try:
            opened=_opens(paste);nominal+=len(opened)
        except (ValueError,ArithmeticError,TypeError,GEOSException):
            absent.append(side);continue
        try:
            if drill_geom is None:raise ValueError("钻孔几何覆盖不完整")
            tolerance=max(.0001,2*(paste.approximation_mm+drill_err)+1e-7)
            for g in opened:
                d=g.distance(drill_geom)
                if not isfinite(d):raise ValueError("净距无效")
                if d>tolerance:gaprows.append(d)
                elif g.buffer(-tolerance).intersection(drill_geom.buffer(-tolerance)).area>1e-9:cross.append((side,g.centroid.x,g.centroid.y))
                else:gaps_unknown.append(side)
        except (ValueError,ArithmeticError,TypeError,GEOSException):gaps_unknown.append(side)
        copper=snap.face(side,"线路");mask=snap.face(side,"阻焊")
        if not (_trust(copper,side,"copper","positive") and _trust(mask,side,"soldermask","negative")):
            uncertain.append(side);continue
        try:
            cu=union_all([g for g,_ in copper.shapes]);ma=union_all([g for g,_ in mask.shapes])
            tolerance=max(.0001,2*(paste.approximation_mm+copper.approximation_mm+mask.approximation_mm)+1e-7)
            lower=cu.buffer(-tolerance).intersection(ma.buffer(-tolerance));upper=cu.buffer(tolerance).intersection(ma.buffer(tolerance))
            for g in opened:
                a=g.buffer(-tolerance).intersection(lower).area
                if a>1e-9:contact.append(a)
                elif g.buffer(tolerance).intersection(upper).area<=1e-9:failed.append((side,g.centroid.x,g.centroid.y))
                else:uncertain.append(side)
        except (ValueError,ArithmeticError,TypeError,GEOSException):uncertain.append(side)
    scope=f"{nominal} 个已确认同面锡膏开口"
    if failed:
        side,x,y=failed[0];p=DirectCheck(TITLE_PASTE,FAIL,f"{len(failed)} 处无露铜交叠",f"{side} ({x:.4f}, {y:.4f})；计入保守几何误差仍无交叠。只判名义开口/露铜关系。")
    elif nominal and not (absent or uncertain) and len(contact)==nominal:
        p=DirectCheck(TITLE_PASTE,PASS,f"{len(contact)}/{nominal}；最小保守交叠 {min(contact):.6f} mm²", "两面明确锡膏、铜与阻焊开窗解析完整（明确空钢网不参与）；不判钢网厚度、面积比、开口大小或实际焊接质量。")
    elif not nominal and not absent:p=DirectCheck(TITLE_PASTE,NA,"明确空钢网","当前输入声明两面无锡膏开口，不推断实际生产路线。")
    else:p=_unknown(TITLE_PASTE,scope+"，部分面/开口不明确，不能按零问题判定。")
    if cross:
        side,x,y=cross[0];g=DirectCheck(TITLE_DRILL,FAIL,f"{len(cross)} 处名义交叠",f"{side} ({x:.4f}, {y:.4f})；需核对是否允许的通孔回流，不直接判焊接不良。")
    elif nominal and not (absent or gaps_unknown) and len(gaprows)==nominal:
        g=DirectCheck(TITLE_DRILL,PASS,f"{len(gaprows)}/{nominal}；最小净距 {min(gaprows):.6f} mm","所有已确认开口与全部已载入通孔名义轮廓分离；不是DIP至SMT工艺距离达标结论。")
    elif not nominal and not absent:g=DirectCheck(TITLE_DRILL,NA,"明确空钢网","无开口可核，未判实际工艺路线。")
    else:g=_unknown(TITLE_DRILL,scope+"，资料/临界接触未完整验证。")
    from .dfm_pasted_pad import inspect as inspect_pasted
    q=inspect_pasted(snap)
    if q.status in ("pass","fail"):
        whole=DirectCheck(TITLE_WHOLE_PAD,PASS if q.status=="pass" else FAIL,
            f"{q.count} 个焊盘；最小名义净距 {q.lowest:.6f} mm",
            f"{q.master_count} 个CAD主焊盘完整匹配；与全部 {q.holes} 个已载入明确通孔逐对核验。"
            f"{q.side} {q.xy}；数值保护±0.000001 mm。{q.reason}")
    elif q.status=="na":whole=DirectCheck(TITLE_WHOLE_PAD,NA,"明确无锡膏开口",q.reason)
    else:whole=_unknown(TITLE_WHOLE_PAD,q.reason)
    return [drill,p,g,whole]
