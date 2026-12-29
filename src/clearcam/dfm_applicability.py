"""Prove scope from positive manufacturing evidence, not missing artwork."""
from .dfm_company import Result
from .dfm_nominal import serious_warnings
from .dfm_drill_report import review_drill_geometry,review_copper,native_mixed_through
from .dfm import circles
from shapely import Point,STRtree
from shapely.errors import GEOSException
from .model import Flash
import math

def multilayer_proof(snapshot):
    """At least two real copper faces and one explicitly spanning PTH with
    concentric surviving land on both faces. Does not claim exact layer count."""
    b=snapshot.board
    if b.preview_only_reason:return None
    copper=review_copper(b)
    n=len(copper)
    levels=[l.copper_level for l in copper]
    if n<2 or set(levels)!=set(range(1,n+1)):return None
    if sum(l.kind=="顶层线路" and l.copper_level==1 for l in copper)!=1 or sum(l.kind=="底层线路" and l.copper_level==n for l in copper)!=1:return None
    faces=[snapshot.face(s,"线路") for s in ("top","bottom")]
    if not all(g.complete and g.shapes and g.layer.file_polarity in ("","positive") for g in faces):return None
    # Strict real copper on two independently declared outer layers is
    # positive design scope evidence even if round-trip drill precision
    # prevents an exact co-centric hole match. Names alone never suffice.
    top,bottom=(g.layer for g in faces)
    if (top.file_function[:3]==("copper","l1","top") and
            bottom.file_function[:2]==("copper",f"l{n}") and
            bottom.file_function[2:3] in (("bot",),("bottom",))
            and top is not bottom and top.name!=bottom.name):
        return Result("条件不适用","同包两面铜具有明确 Gerber FileFunction 外层层号，严格解析均完整且实际剩余铜非空；证明设计不是单面铜板，排除单面板插件专用条款。不判断实物或孔/引脚尺寸。",None,"明确顶、底铜层设计证据","仅单面板插件适用")
    try:
        fs=[[(g,f) for g,f in face.shapes if isinstance(f,Flash)] for face in faces]
        if not all(fs):return None
        trees=[STRtree([g for g,_ in f]) for f in fs]
        for d in review_drill_geometry(b):
            if not (d.drill_plated is True and d.drill_depth=="through" and d.drill_span==(1,n) and circles(d)):continue
            if serious_warnings(d) or d.file_polarity not in ("","positive"):continue
            if d.file_function and d.file_function[:4]!=("plated","1",str(n),"pth") and not native_mixed_through(d,1,n):
                continue
            for f in d.flashes:
                x,y=f.center.x,f.center.y
                if not math.isfinite(x) or not math.isfinite(y) or f.aperture.size_x<=0:continue
                q=Point(x,y)
                hole=q.buffer(f.aperture.size_x/2,quad_segs=24)
                good=True
                for t,rr in zip(trees,fs):
                    matched=[g for i in t.query(q,predicate="covered_by") for g,o in (rr[int(i)],)
                        if math.hypot(o.center.x-x,o.center.y-y)<=1e-5 and g.covers(hole)]
                    if len(matched)!=1:good=False;break
                if good:
                    return Result("条件不适用","同包顶底铜面均完整非空，明确金属化通孔跨两面并与两面同心铜焊盘精确匹配；证明不是单面铜板。仅排除单面板专用条款，不判断孔或引脚尺寸合格。",(x,y),"顶、底两面铜 + 跨层PTH","仅单面板插件适用")
    except (ValueError,ArithmeticError,GEOSException):return None
    return None
