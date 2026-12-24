"""Independent local manufacturing checklist. No network or credential dependency."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re

from .measure import board_holes, point_segment_closest, segment_segment_closest
from .model import Board


@dataclass(frozen=True)
class Result:
    status: str
    note: str
    xy: tuple | None = None


@dataclass(frozen=True)
class Facts:
    material: str = ""
    copper_oz: str = ""
    thickness_mm: str = ""
    drill_role_confirmed: bool = False
    split: str = ""
    wave_side: str = ""
    structure: str = ""


CHECKS = {"silk", "dip_smt", "via_min", "al_width", "thin_vcut"}
PENDING = "待补证据"
CANDIDATE = "风险候选"


def load_catalog(path):
    path = Path(path)
    if path.stat().st_size > 320000:
        raise ValueError("规则文件过大。")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if set(data) != {"schema", "source", "rules", "thresholds"} or data["schema"] != 1:
        raise ValueError("不支持的公司规则格式。")
    def valid(val,n):
        return isinstance(val,str) and bool(val.strip()) and len(val)<=n and all(c.isprintable() for c in val)
    if not valid(data["source"],120) or not 0 < len(data["rules"]) <= 400:
        raise ValueError("规则来源或项目数量无效。")
    seen=set()
    for item in data["rules"]:
        if (set(item)!={"id","page","title","scope","evidence","check"} or not valid(item["id"],30)
            or item["id"] in seen or type(item["page"]) is not int or not 1<=item["page"]<=3000
            or not valid(item["title"],160) or not valid(item["scope"],200) or not valid(item["evidence"],240)
            or item["check"] not in CHECKS|{""}):
            raise ValueError("评审项字段无效或编号重复。")
        seen.add(item["id"])
    thresholds=data["thresholds"]
    if set(thresholds)!={"silk","dip_low","dip_high","thin_vcut","hole_by_thickness","al_width_by_copper"}:
        raise ValueError("公司阈值字段不匹配。")
    def scalar(x):
        return type(x) in (int,float) and math.isfinite(x) and 0 < x <= 100
    for k in ("silk","dip_low","dip_high","thin_vcut"):
        if not scalar(thresholds[k]):
            raise ValueError("公司阈值无效。")
    if thresholds["dip_low"]>thresholds["dip_high"]:
        raise ValueError("DIP 距离档位无效。")
    for key in ("hole_by_thickness","al_width_by_copper"):
        m=thresholds[key]
        if not isinstance(m,dict) or not 0<len(m)<=30 or any(
            not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",k) or not scalar(float(k)) or not scalar(v)
            for k,v in m.items()):
            raise ValueError("尺寸档位无效。")
    return data


def default_catalog():
    # Source checkout only. The user-supplied profile is not packaged.
    return Path(__file__).resolve().parents[2] / "local_rules" / "process-review.json"


def _one(board, kind):
    layers=[l for l in board.layers if l.kind==kind]
    if len(layers)!=1:
        return None
    l=layers[0]
    if l.negative or l.warnings or l.object_count>50000 or any(
        obj.polarity!="D" for objs in (l.draws,l.flashes,l.regions) for obj in objs):
        return None
    return l


def _shape(f):
    a=f.aperture
    x,y=f.center.x,f.center.y
    w,h=a.size_x,a.size_y_or_x
    if (a.hole or a.macro_geometry or not all(map(math.isfinite,(x,y,w,h,a.rotation)))
            or min(w,h)<=0 or max(w,h)>1000):
        return None
    if a.shape.upper()=="C" and w==h:
        return x,y,w/2,w/2,True
    if a.shape.upper()=="R" and a.rotation%90==0:
        if a.rotation%180!=0:
            w,h=h,w
        return x,y,w/2,h/2,False
    return None


def _centers(layer):
    if not layer:
        return {}
    out={}
    for f in layer.flashes:
        s=_shape(f)
        if s is not None:
            k=(round(s[0],5),round(s[1],5))
            out[k]=s if k not in out else None
    return {k:v for k,v in out.items() if v is not None}


def _contained(pad, opening):
    # Same-centre only, strict simple geometry; reject mismatched shape types.
    return pad[-1]==opening[-1] and pad[2]<=opening[2]+1e-9 and pad[3]<=opening[3]+1e-9


def _d_circle(c, target):
    x,y,w,h,circle=target
    dx,dy=abs(c[0]-x),abs(c[1]-y)
    d=math.hypot(dx,dy)-w if circle else math.hypot(max(dx-w,0),max(dy-h,0))
    return max(0.,d-c[2])


def _silk_dist(start,end,pen,pad):
    x,y,w,h,circle=pad
    if circle:
        a=point_segment_closest((x,y),start,end)
        return max(0.,math.dist((x,y),a)-w-pen)
    if any(abs(p[0]-x)<=w and abs(p[1]-y)<=h for p in (start,end)):
        return 0.
    box=[(x-w,y-h),(x+w,y-h),(x+w,y+h),(x-w,y+h)]
    best=math.inf
    for a,b in zip(box,box[1:]+box[:1]):
        p,q=segment_segment_closest(start,end,a,b)
        best=min(best,math.dist(p,q))
    return max(0.,best-pen)


def _silk(board,limit):
    worst=None
    tested=0
    near=0
    for face in ("顶层","底层"):
        silk=_one(board,face+"丝印")
        copper=_centers(_one(board,face+"线路"))
        mask=_centers(_one(board,face+"阻焊"))
        pads=[p for k,p in copper.items() if k in mask and _contained(p,mask[k])]
        if not silk or not pads:
            continue
        if len(pads)*len(silk.draws)>400000:
            return Result(PENDING,"图元数量超过当前精确初筛预算；需分区或人工复核。")
        for d in silk.draws:
            if d.arc or not d.aperture.is_round or d.aperture.macro_geometry:
                continue
            width=d.aperture.size_x
            if not math.isfinite(width) or width<=0:
                continue
            a,b=(d.start.x,d.start.y),(d.end.x,d.end.y)
            if not all(map(math.isfinite,a+b)):
                continue
            for p in pads:
                tested+=1
                if min(a[0],b[0])-width/2>p[0]+p[2]+limit or max(a[0],b[0])+width/2<p[0]-p[2]-limit:
                    continue
                if min(a[1],b[1])-width/2>p[1]+p[3]+limit or max(a[1],b[1])+width/2<p[1]-p[3]-limit:
                    continue
                dist=_silk_dist(a,b,width/2,p)
                if dist<limit-1e-9:
                    near+=1
                    if worst is None or dist<worst[0]:
                        worst=dist,(p[0],p[1]),face
    if worst:
        d,xy,face=worst
        return Result(CANDIDATE,f"{face}最小候选净距 {d:.3f} mm，参考 {limit:g} mm；发现 {near} 个图元对。仅覆盖直线丝印与同心圆/矩形裸露铜盘。",xy)
    if tested:
        return Result("初筛未发现",f"已检查 {tested} 个简单图元对；未覆盖弧、面、偏心开窗或非简单图元。")
    return Result(PENDING,"需可信的同面铜、阻焊、丝印及可识别的简单图元；不能仅用丝印仿真判断。")


def _regular_keys(holes):
    # Repeated orthogonal pitch is a signal, not positive identification.
    byx={}
    byy={}
    for x,y in holes:
        byx.setdefault(round(x,4),[]).append((x,y))
        byy.setdefault(round(y,4),[]).append((x,y))
    hits=set()
    for groups,axis in ((byx,1),(byy,0)):
        for keys in groups.values():
            keys.sort(key=lambda p:p[axis])
            for a,b,c in zip(keys,keys[1:],keys[2:]):
                d=b[axis]-a[axis]
                if .6<=d<=12 and abs(c[axis]-b[axis]-d)<=.02:
                    hits.update((a,b,c))
    return hits


def _dip_smt(board,facts,low,high):
    if facts.wave_side not in ("顶层","底层"):
        return Result(PENDING,"请先确认波峰焊面；非波峰焊由工程师判不适用。")
    face=facts.wave_side
    copper=_centers(_one(board,face+"线路"))
    mask=_centers(_one(board,face+"阻焊"))
    paste=_centers(_one(board,face+"钢网"))
    if not copper or not mask or not paste:
        return Result(PENDING,"缺少可信的同面铜、阻焊或钢网，不能用无钻孔代替 SMT 证据。")
    drilled=[l for l in board.layers if l.kind=="钻孔"]
    if not drilled or any(l.negative or l.warnings or l.object_count>25000 for l in drilled):
        return Result(PENDING,"缺有效钻孔或钻孔数据不完整。")
    holes=list(board_holes(Board(layers=drilled)))
    if not holes:
        return Result(PENDING,"没有可靠的圆孔/槽孔记录。")
    pth={}
    for l in drilled:
        if l.drill_plated is not True or l.drill_depth in ("blind","buried"):
            continue
        for f in l.flashes:
            p=_shape(f)
            if f.polarity=="D" and p and p[-1]:
                pth[round(p[0],5),round(p[1],5)]=p
    exposed={k:p for k,p in copper.items() if k in mask and _contained(p,mask[k])}
    annular={k:p for k,p in exposed.items() if k in pth and p[-1] and pth[k][2]+.08<=p[2]}
    group=_regular_keys(annular)
    dip=[annular[k] for k in group]
    if not dip:
        return Result(PENDING,"没有可靠的成组通镀孔候选，不能把孤立过孔当 DIP。")
    smt_input=[p for k,p in exposed.items() if k in paste and _contained(paste[k],p)]
    if len(smt_input)*len(holes)>450000 or len(smt_input)*len(dip)>450000:
        return Result(PENDING,"候选数量超过初筛预算，需分区或用封装映射。")
    # Conservative: exclude any overlapping drill circumscribed envelope.
    smt=[]
    for p in smt_input:
        if all(abs(h.x-p[0])>p[2]+h.major/2 or abs(h.y-p[1])>p[3]+h.major/2 for h in holes):
            smt.append(p)
    if not smt:
        return Result(PENDING,"没有匹配铜/阻焊/钢网且无钻孔的 SMT 候选。")
    d,xy=min((_d_circle(a,b),(a[0],a[1])) for a in dip for b in smt)
    if d<low-1e-9:
        return Result(CANDIDATE,f"候选最小净距 {d:.3f} mm，低于已配置的两个高度档（{low:g}/{high:g} mm）。请确认 DIP/SMT 归属，未作正式判定。",xy)
    if d<high-1e-9:
        return Result(PENDING,f"候选净距 {d:.3f} mm；需确认对应 SMT 高度后选 {low:g} 或 {high:g} mm 限值。",xy)
    return Result("初筛未发现",f"这批候选最小净距 {d:.3f} mm；未确认器件归属或治具阴影，不代表整板符合。",xy)


def review(board, catalog, facts):
    c=catalog["thresholds"]
    cache={}
    pending=Result(PENDING,"需按右列证据逐项确认；软件未代判。")
    def evaluate(key):
        if key in cache: return cache[key]
        if not key: return pending
        if key in {"silk","dip_smt","via_min","al_width"} and (not board.layers or board.preview_only_reason):
            return Result(PENDING,"未载入可信生产图层，或工程仅供预览。")
        if key=="silk":
            result=_silk(board,c["silk"])
        elif key=="dip_smt":
            result=_dip_smt(board,facts,c["dip_low"],c["dip_high"])
        elif key=="thin_vcut":
            thickness=float(facts.thickness_mm) if facts.thickness_mm else None
            if thickness is None or not facts.split:
                result=Result(PENDING,"需确认生产板厚和实际分板方式。")
            elif facts.split=="V 割" and thickness<c["thin_vcut"]:
                result=Result(CANDIDATE,f"板厚 {thickness:g} mm < {c['thin_vcut']:g} mm，且采用 V 割；按限制条款复核。")
            else:
                result=Result("初筛未触发","已填写的板厚与分板方式未触发本条限制。")
        elif key=="via_min":
            limit=c["hole_by_thickness"].get(facts.thickness_mm)
            if not limit or not facts.drill_role_confirmed:
                result=Result(PENDING,"须确认已配置的板厚档位及来源是专用成品过线孔；不对未知档位插值。")
            else:
                active=[l for l in board.layers if l.kind=="钻孔"]
                if len(active)!=1 or active[0].drill_plated is not True or active[0].warnings or active[0].negative:
                    result=Result(PENDING,"需要唯一、明确镀性的过线孔钻孔层。")
                elif active[0].draws or active[0].regions:
                    result=Result(PENDING,"混入槽或复杂对象，不能当作专用圆形成品过线孔。")
                else:
                    holes=list(board_holes(Board(layers=active)))
                    if not holes or len(holes)!=len(active[0].flashes) or any(h.shape!="circle" for h in holes):
                        result=Result(PENDING,"钻孔层中有不能确认为圆孔的对象。")
                    else:
                        h=min(holes,key=lambda x:x.minor)
                        state=CANDIDATE if h.minor<limit-1e-9 else "初筛未触发"
                        result=Result(state,f"最小成品孔 Ø{h.minor:.3f} mm；本档参考 Ø{limit:g} mm（{len(holes)} 个圆孔）。",(h.x,h.y))
        else:
            limit=c["al_width_by_copper"].get(facts.copper_oz)
            if facts.material=="非铝基板":
                result=Result("条件不适用","本条仅适用于铝基板；不用于普通 FR-4。")
            elif facts.material!="铝基板" or not limit:
                result=Result(PENDING,"需确认铝基板及适用的铜厚档位；普通板不套此阈值。")
            else:
                lines=[d for k in ("顶层线路","底层线路") if (l:=_one(board,k)) is not None
                       for d in l.draws if not d.arc and d.aperture.is_round
                       and not d.aperture.macro_geometry and 0<d.aperture.size_x<=100]
                if not lines:
                    result=Result(PENDING,"无可识别的正片圆光圈走线。")
                else:
                    d=min(lines,key=lambda x:x.aperture.size_x)
                    w=d.aperture.size_x
                    result=Result(CANDIDATE if w<limit-1e-9 else "初筛未触发",
                                  f"最小名义走线光圈 {w:.3f} mm；参考线宽 {limit:.3f} mm。未检查铜间距与局部缩颈，描线填铜须人工排除。",
                                  (d.start.x,d.start.y))
        cache[key]=result
        return result
    def scoped(item):
        title = item["title"].replace(" ", "")
        if facts.material == "非铝基板" and re.match(r"^(检查|核对|确认)铝基板", title):
            return Result("本条件不适用", "已确认非铝基板；仅铝基板适用的专项不进入复核。")
        if facts.structure == "刚性单板" and re.match(r"^(检查|核对|确认)(FPC|刚挠)", title, re.I):
            return Result("本条件不适用", "已确认纯刚性结构；柔性或刚挠专项不进入复核。")
        return evaluate(item["check"])
    return [(item,scoped(item)) for item in catalog["rules"]]
