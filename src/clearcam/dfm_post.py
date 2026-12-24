"""Local board-frame ICT and finishing measurements, millimetres."""
from collections import Counter
import math
import re

from shapely import LineString, Point as XY, Polygon, STRtree, union_all
from shapely.errors import GEOSException
from shapely.ops import nearest_points

from .copper import Feature, CopperIndex, edge_minimum
from .model import Point

LABEL = dict(contact="ICT 定心接触直径", pitch="ICT 中心间距", gap="ICT 露铜边缘净距",
             edge="ICT 露铜到板边", access="ICT 露铜到器件", cut="分板路径净距",
             coat="涂覆规划净距", neighbour="返修本体避让", rim="返修本体到板边",
             tool="返修工具平面净距")
SIDES = {"top":"顶层", "bottom":"底层"}


def validate(post):
    def require(condition):
        if not condition:
            raise ValueError("后加工参数无效")

    def length(v, allow_zero=False):
        require(type(v) in (int,float) and 0 <= v <= 1e6 and (allow_zero or v>0))

    def point(p):
        require(type(p) is list and len(p)==2 and
                all(type(v) in (int,float) and -1e6<=v<=1e6 for v in p))

    schema = {"points": {"id","side","xy"}, "cuts":{"id","kind","line"},
              "coat":{"id","side","polygon"}, "keepout":{"id","side","polygon"},
              "obstacles":{"id","side","polygon"}, "tools":{"ref","side","polygon"}}
    require(isinstance(post,dict) and post.get("frame")=="board_top_mm")
    require(set(post)<=set(schema)|{"frame","test_side","probe_mm","limits"})
    require(post.get("test_side","both") in ("both","top","bottom"))
    if "probe_mm" in post:
        length(post["probe_mm"])
    limits = post.get("limits",{})
    require(isinstance(limits,dict) and set(limits)<=set(LABEL))
    for v in limits.values():
        length(v,True)
    budget = 50000
    for key,fields in schema.items():
        items = post.get(key,[])
        require(type(items) is list and len(items)<=2000)
        seen = set()
        for item in items:
            require(isinstance(item,dict))
            allowed = fields | ({"width_mm"} if key=="cuts" else set())
            require(fields<=set(item)<=allowed)
            name = item.get("id",item.get("ref"))
            require(isinstance(name,str) and re.fullmatch(r"[\w][\w.-]{0,47}",name))
            require(name.upper() not in seen)
            seen.add(name.upper())
            if key!="cuts":
                require(item["side"] in SIDES)
            if key=="points":
                point(item["xy"])
                continue
            coords = item.get("line",item.get("polygon"))
            require(type(coords) is list and len(coords)>=2)
            budget -= len(coords)
            require(budget>=0)
            for xy in coords:
                point(xy)
            require(all(a!=b for a,b in zip(coords,coords[1:])))
            if key=="cuts":
                require(item["kind"] in ("vcut","route","break"))
                if "width_mm" in item:
                    length(item["width_mm"])
                line = LineString(coords)
                require(line.is_simple and line.length>0)
            else:
                require(len(coords)>=3)
                poly = Polygon(coords)
                require(poly.is_valid and poly.area>0)


def _point(g):
    return Point(g.x,g.y)


def _nearest(tree, shape, exclude=None):
    if not len(tree):
        return None
    if exclude is None:
        return int(tree.nearest(shape))
    # Exclude only this item, not identical overlapping neighbours.
    hits = tree.query(shape,predicate="intersects")
    for j in hits:
        if j!=exclude:
            return int(j)
    ids = tree.query_nearest(shape,exclusive=True,all_matches=False)
    return int(ids[0]) if len(ids) else None


def _ict(board,side,post,get,send):
    prefix = SIDES[side]
    def single(kind):
        found = [l for l in board.layers if l.kind==prefix+kind]
        return found[0] if len(found)==1 else None

    copper,mask = single("线路"),single("阻焊")
    explicit = [p for p in post.get("points",[]) if p["side"]==side]
    if not copper or not mask or mask.file_polarity!="negative":
        if copper or explicit or post.get("test_side")==side:
            send("contact","需唯一同面铜层和明确负极性阻焊开窗。")
        return []
    pads = [f for f in get(copper) if f.flash]
    pad_shapes = [f.surface() for f in pads]
    tree = STRtree(pad_shapes)
    openings = [f.surface() for f in get(mask)]
    windows = STRtree(openings)
    drill_layers = [l for l in board.layers if l.kind=="钻孔"]
    if any(l.file_polarity not in ("","positive") or l.regions or
           any(o.polarity!="D" for o in (*l.flashes,*l.draws)) for l in drill_layers):
        raise ValueError("钻孔几何不确定")
    drills = STRtree([f.surface() for l in drill_layers for f in get(l)])
    targets = [(p["id"],Point(*p["xy"]),False) for p in explicit]
    defined = {p for _,p,_ in targets}
    for f in pads:
        if f.flash.aperture.pad_function=="TESTPAD" and f.flash.center not in defined:
            defined.add(f.flash.center)
            targets.append((f"TestPad D{f.flash.aperture.code}",f.flash.center,True))
    if not targets:
        send("contact","缺 X2 TestPad 或显式探测点，普通焊盘不计入。")
        return []
    mapped = []
    for name,p,auto in targets:
        center = XY(p.x,p.y)
        ids = tree.query(center,predicate="within")
        if len(ids)!=1:
            send("contact",name+" 铜面缺失或映射不唯一。",p)
            continue
        i = int(ids[0])
        f = pads[i]
        if ((auto and (f.flash.aperture.pad_function!="TESTPAD" or f.flash.center!=p))
                or f.flash.aperture.pad_function not in ("TESTPAD","") or
                len(drills.query(pad_shapes[i],predicate="intersects"))):
            send("contact",name+" 功能冲突或含钻孔，排除过孔。",p)
            continue
        hits = windows.query(pad_shapes[i],predicate="intersects")
        opening = union_all([openings[j] for j in hits])
        surface = pad_shapes[i].intersection(opening)
        parts = [g for g in getattr(surface,"geoms",(surface,))
                 if g.geom_type=="Polygon" and g.contains(center)]
        if len(parts)!=1:
            send("contact",name+" 中心被阻焊遮挡或露铜不连续。",p)
            continue
        mapped.append((i,name,p,auto,parts[0],opening))
    counts = Counter(t[0] for t in mapped)
    result = []
    for i,name,p,auto,part,opening in mapped:
        if counts[i]>1:
            send("contact",name+" 同一闪光有重复定义，未计入。",p)
            continue
        f = pads[i]
        center = XY(p.x,p.y)
        if f.radius and opening.covers(pad_shapes[i]):
            diameter = 2*(f.radius-f.core.distance(center))
            feature = Feature(f.core,f.radius,p)
        else:
            diameter = 2*part.boundary.distance(center)
            feature = Feature(part,0,p,True)
        if diameter<=0:
            send("contact",name+" 临界露铜，需复核。",p)
            continue
        source = "X2" if auto else "显式坐标"
        send("contact",f"{source} {name}，定心内切圆，露铜约 {part.area:.6g} mm²。"
             "圆边裁剪近似，未验证针床、网络覆盖或 Z 向可达。",p,diameter)
        result.append((feature,name))
    return result


def _coat(post,side,points,send):
    def regions(key):
        return [(Polygon(o["polygon"]),o["id"]) for o in post.get(key,[]) if o["side"]==side]
    planned = regions("coat")
    blocked = regions("keepout")+[(f.surface(),name) for f,name in points]
    if not planned or not blocked:
        if planned or (blocked and post.get("coat")):
            send("coat","需同面规划涂覆区与明确禁涂区或已确认测试点。")
        return
    plan = union_all([g for g,_ in planned])
    for area,name in blocked:
        overlap = area.intersection(plan)
        gap = area.distance(plan)
        location = overlap.representative_point() if not overlap.is_empty else nearest_points(area,plan)[0]
        send("coat",f"{name} 与同面涂覆规划并集重叠 {overlap.area:.8g} mm²，"
             "零净距含边界接触，测试点圆边近似。未验证实际遮盖、厚度或偏移。",
             _point(location),gap)


def _cuts(post,items,send):
    if not items:
        if post.get("cuts"):
            send("cut","缺已确认本体或可映射焊盘候选。")
        return
    from .dfm_pcba import minimum
    index = CopperIndex(f for f,_ in items)
    by_point = {(id(f.point),tag):f for f,tag in items}
    for path in post.get("cuts",[]):
        line = LineString(path["line"])
        radius = path.get("width_mm",0)/2
        ref = Feature(line,radius,Point(*path["line"][0]))
        gap,_,_,tag,p = minimum([(ref,path["id"])],items,index=index)
        target = by_point[id(p),tag]
        location = nearest_points(line,target.core)[0]
        mode = f"刀宽 {2*radius:g} mm 的扫掠边界" if radius else "中心线，未提供刀宽"
        send("cut",f"{path['kind']} {path['id']} 到 {tag} ({p.x:g},{p.y:g})，{mode}。"
             "圆端路径，定位最近路径点，未验证应力与夹持。",_point(location),gap)


def _rework(post,side,bodies,send,edge):
    obstacles = [(Polygon(o["polygon"]),o["id"]) for o in post.get("obstacles",[]) if o["side"]==side]
    items = [(f.core,name) for f,name in bodies]+obstacles
    tree = STRtree([g for g,_ in items])
    positions = {name:i for i,(_,name) in enumerate(bodies)}
    def check(key,shape,i,ref):
        if not shape.intersects(items[i][0]):
            send(key,ref+" 工具包络与目标不相交，核对坐标。",bodies[i][0].point)
            return
        j = _nearest(tree,shape,i)
        if j is None:
            send(key,ref+" 缺同面已确认障碍或邻件。",bodies[i][0].point)
            return
        other,name = items[j]
        overlap = shape.intersection(other)
        p = overlap.representative_point() if not overlap.is_empty else nearest_points(shape,other)[0]
        send(key,f"{ref} ↔ {name}，平面重叠 {overlap.area:.8g} mm²，仅已确认轮廓，未验证热场与三维可达。",
             _point(p),shape.distance(other))
    for i,(f,ref) in enumerate(bodies):
        check("neighbour",f.core,i,ref)
    edge("rim",bodies,"返修本体，仅板边候选，不代表分板路径。")
    tools = [o for o in post.get("tools",[]) if o["side"]==side]
    if bodies and not tools:
        send("tool","缺同面返修工具平面包络，未估算工具净距。")
    for obj in tools:
        ref = obj["ref"].upper()
        if ref not in positions:
            send("tool",ref+" 缺同面唯一已装本体，需核对 BOM、位号和坐标。")
        else:
            check("tool",Polygon(obj["polygon"]),positions[ref],ref)


def measure(board, data, bodies, candidates, get, outline, rows, title):
    from .dfm_pcba import minimum
    post = data.get("post",{})
    limits = post.get("limits",{})
    probe = post.get("probe_mm",0)

    def send(key,note,point=None,value=None):
        limit = limits.get(key,0)
        if key=="contact":
            limit = max(limit,probe)
            if probe:
                note += f" 探针直径 {probe:g} mm。"
        limit = limit or None
        status = "待复核" if value is None else "未配置" if limit is None else "候选实测"
        if value is not None and (value<=0 or (limit and value<limit)):
            status = "风险候选"
        rows.append((status,LABEL[key],value,limit,SIDES[side],
                     point.x if point else None,point.y if point else None,
                     "本地平面几何，非工艺验收",note,"PCBA 本地",data["version"],title))

    def edge(key,items,note):
        if not items:
            return
        if not outline or outline[2][0]:
            send(key,"缺可靠闭合板框。")
            return
        best,reason = edge_minimum(outline,[(side,CopperIndex(f for f,_ in items))])
        if best:
            gap,_,p,*_ = best
            name = next(tag for f,tag in items if f.point is p)
            send(key,name+" "+note+" 含内轮廓，圆弧折线近似，零含相交。",p,gap)
        else:
            send(key,reason)

    def pair(key,left,right=None):
        answer = minimum(left,right)
        if answer:
            gap,p,a,b,q = answer
            send(key,f"{a} ↔ {b} ({q.x:g},{q.y:g}) mm。仅同面平面距离，裁剪圆边近似。",p,gap)

    if not any(l.kind in ("顶层线路","底层线路") for l in board.layers) and not post.get("points"):
        side = "top"
        send("contact","无外层铜或测试点位置资料。")
    for side,prefix in SIDES.items():
        parts = bodies.get((side,"SMT"),[])+bodies.get((side,"DIP"),[])
        pads = candidates.get(prefix,[])
        points = []
        try:
            if post.get("test_side","both") in ("both",side):
                points = _ict(board,side,post,get,send)
                centers = [(Feature(XY(f.point.x,f.point.y),0,f.point),name) for f,name in points]
                pair("pitch",centers)
                pair("gap",points)
                pair("access",points,parts)
                edge("edge",points,"测试点有效露铜。")
                if points and not parts:
                    send("access","缺同面已装本体，不能评估器件避让。")
            elif any(o["side"]==side for o in post.get("coat",[])):
                # Selecting a fixture face must not remove opposite-side coating exclusions.
                points = _ict(board,side,post,get,lambda *args: None)
        except (ValueError,ArithmeticError,GEOSException):
            send("contact","铜、阻焊或钻孔几何不完整，未确认可探测面。")
        if side=="top":
            if not post.get("cuts"):
                send("cut","缺显式分板路径，普通板框不作分板线。")
            if not post.get("coat"):
                send("coat","缺同坐标系预期涂覆图，不推断实际遮盖。")
            if not any(bodies.values()):
                send("neighbour","缺已确认装配的器件本体，未估算返修空间。")
        for key,fn,args in (("cut",_cuts,(post,parts+pads,send)),
                            ("coat",_coat,(post,side,points,send)),
                            ("tool",_rework,(post,side,parts,send,edge))):
            try:
                fn(*args)
            except (ValueError,ArithmeticError,GEOSException):
                send(key,"几何运算不完整，需复核。")
