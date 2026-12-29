"""Local assembly evidence. Never infer component bodies from flash patterns."""
from collections import Counter
import math

from .model import Aperture, Flash, Point
from .dfm_nominal import nominal_contours

PCBA = dict(smt_edge="SMT 候选焊盘到板边", mixed_pad="SMT-DIP 焊盘净距",
            dip_gap="DIP 候选焊盘净距", hole_paste="DIP 孔到 SMT 锡膏开窗",
            wave_gap="波峰焊面桥连间距候选", body_edge="器件本体到板边",
            smt_body="SMT-SMT 本体净距", mixed_body="SMT-DIP 本体净距",
            placement="BOM 与坐标核对", evidence="PCBA 识别依据")


def minimum(left, right=None, *, index=None):
    """Items are (Feature, evidence). Prune by current surface upper bound."""
    from .copper import CopperIndex, box
    same = right is None
    if same:
        right = left
    if not left or len(right) <= int(same):
        return None
    if index is None:
        index = CopperIndex(f for f,_ in right)
    best = None
    visits = 0
    for i, (f, label) in enumerate(left):
        seed = (i+1)%len(right) if same else index.tree.nearest(f.core)
        bound = max(0., right[seed][0].distance(f.core)-f.radius)
        if best:
            bound = min(bound,best[0])
        r = bound + f.radius + index.max_radius + 1e-9
        x,y,u,v = f.core.bounds
        for j in index.tree.query(box(x-r,y-r,u+r,v+r)):
            if same and j <= i:
                continue
            visits += 1
            if visits > 500000:
                raise ValueError("候选过密，未完成净距计算")
            g, other = right[j]
            gap = max(0.,g.distance(f.core)-f.radius)
            if not math.isfinite(gap):
                raise ValueError("无效净距")
            if best is None or gap < best[0]:
                best = gap, f.point, label, other, g.point
                if gap == 0:
                    return best
    return best


def _bodies(board, bom, emit, pair, edge, bodies):
    from .copper import _shape
    refs = Counter(c.refdes.strip().upper() for c in board.components)
    if not refs or bom is None:
        emit("placement","缺 BOM 或坐标，未确认装配状态和本体尺寸。")
        return
    missing = 0
    for ref,(state,_) in bom.index.items():
        if state=="normal" and ref not in refs:
            emit("placement",f"{ref} 明确装配，坐标表未找到，核对导出范围。")
    for c in board.components:
        ref = c.refdes.strip().upper()
        state = bom.index.get(ref,("missing",()))[0]
        point = Point(c.x,c.y) if all(map(math.isfinite,(c.x,c.y))) else None
        if refs[ref]!=1 or state!="normal":
            reason = "坐标位号重复" if refs[ref]!=1 else {
                "missing":"BOM 未找到", "unknown":"BOM 重复或装配状态不明",
                "dnp":"DNP 仍在坐标表，已排除"}.get(state,"状态未知")
            emit("placement",f"{ref} {reason}",c.side,point)
            continue
        if not c.body or not point or c.side not in ("top","bottom"):
            missing += 1
            continue
        kind,w,h,a = c.body
        if kind not in ("SMT","DIP") or not 0 <= a < 360:
            missing += 1
            continue
        shape = _shape(Flash(point,Aperture(0,"R",w,h,rotation=a)))
        bodies.setdefault((c.side,kind),[]).append((shape,ref))
    if missing:
        emit("placement",f"{missing} 项缺明确矩形本体、安装类型或板顶视角坐标，未测本体。")
    for side in ("top","bottom"):
        smt = bodies.get((side,"SMT"),[])
        dip = bodies.get((side,"DIP"),[])
        note = "仅明确装配的矩形本体，板顶视角。"
        edge("body_edge",side,smt+dip,note)
        pair("smt_body",side,smt,None,note)
        pair("mixed_body",side,smt,dip,note)


def _side(board, side, get, emit, pair, edge, process, candidates):
    from .copper import STRtree, _shape
    from .dfm import circles

    def one(kind):
        layers = [l for l in board.layers if l.kind==side+kind]
        if len(layers)>1:
            raise ValueError("同面多份"+kind+"，映射不唯一")
        return layers[0] if layers else None

    copper, paste, mask = one("线路"), one("钢网"), one("阻焊")
    if not copper:
        if paste:
            emit("evidence","锡膏开窗缺同面铜层。",side)
        return
    if not paste and not any(l.kind=="钻孔" for l in board.layers):
        emit("evidence","缺同面锡膏图及明确 PTH 孔，不能识别贴装或插件焊盘。",side)
        return
    pads = [f for f in get(copper) if f.flash is not None]
    surfaces = [f.surface() for f in pads]
    tree = STRtree(surfaces)
    from .dfm_pad_master import match_master
    master=board.reported_pad_masters.get("top" if side=="顶层" else "bottom")
    pad_master=match_master(master,list(zip(surfaces,[f.flash for f in pads]))) if master else None
    master_ids={i for i,_,_ in pad_master.matched} if pad_master and pad_master.complete else set()
    windows = []
    if mask and mask.file_polarity=="negative":
        windows = [f.surface() for f in get(mask)]
    window_tree = STRtree(windows)
    holes, dip, exposed, smt, openings = [], [], [], [], []
    used = set()
    exposed_smt = []
    from .dfm_drill_report import review_drill_geometry,review_copper,straight_slots,native_mixed_through,verified_native_slots
    review_layers=review_copper(board)
    levels = [l.copper_level for l in review_layers]
    n = len(levels)
    stack = (n>=2 and set(levels)==set(range(1,n+1)) and
             any(l.kind=="顶层线路" and l.copper_level==1 for l in review_layers) and
             any(l.kind=="底层线路" and l.copper_level==n for l in review_layers))
    rejected = 0
    drills = []
    for d in review_drill_geometry(board):
        valid = (stack and d.drill_plated is True and d.drill_depth=="through"
                 and d.drill_span==(1,n) and circles(d)
                 and (not d.file_function or d.file_function[:4]==("plated","1",str(n),"pth") or native_mixed_through(d,1,n)))
        if straight_slots(d) and (d.reported_drill_plating and d.reported_drill_through or stack and verified_native_slots(d,n)):
            # Confirmed slots obstruct SMT candidates, but are not inferred DIP pads.
            drills.extend((_shape(obj),False,d.name) for obj in d.draws)
            continue
        if not circles(d):
            raise ValueError("钻孔含槽、警告或未知图形，无法排除孔位冲突")
        for flash in d.flashes:
            component_hole = (d.native_drill_function.get(flash.aperture.code)=="component"
                              if d.native_drill_dialect else flash.aperture.pad_function in ("","COMPONENTDRILL"))
            drills.append((_shape(flash),valid and component_hole,d.name))
    hole_shapes = [h.surface() for h,_,_ in drills]
    hole_tree = STRtree(hole_shapes)

    def match(shape):
        ids = tree.query(shape,predicate="intersects")
        if len(ids)==1 and surfaces[ids[0]].covers(shape):
            return int(ids[0])
        return None

    def visible(i):
        hits = window_tree.query(surfaces[i],predicate="covered_by")
        return len(hits)==1 and len(tree.query(windows[hits[0]],predicate="intersects"))==1

    for (h,valid,name),shape in zip(drills,hole_shapes):
        i = match(shape)
        if (not valid or i is None or pads[i].flash.aperture.pad_function!="COMPONENTPAD"
                or len(hole_tree.query(surfaces[i],predicate="intersects"))!=1
                or surfaces[i].boundary.intersects(shape)):
            rejected += 1
            continue
        used.add(i)
        tag = f"{name} PTH L1-L{n} + ComponentPad"
        holes.append((h,tag))
        dip.append((pads[i],tag))
        if visible(i):
            exposed.append((pads[i],tag))
    if paste:
        if paste.file_polarity not in ("","positive"):
            raise ValueError("锡膏图极性无法确认")
        for opening in get(paste):
            shape = opening.surface()
            i = match(shape)
            if (i is None or pads[i].flash.aperture.pad_function not in ("","SMDPAD","BGAPAD")
                    or len(hole_tree.query(surfaces[i],predicate="intersects"))
                    or (mask and not visible(i) and not (i in master_ids and mask.file_polarity==""))):
                rejected += 1
                continue
            # Untagged flashes need independent corroboration. A large
            # rectangular fill underneath a small paste flash is not a pad.
            if not pads[i].flash.aperture.pad_function and not (
                    i in master_ids and shape.covers(pads[i].core.centroid) or
                    shape.equals(surfaces[i]) or (mask and visible(i)
                    and shape.covers(pads[i].core.centroid))):
                rejected += 1
                continue
            tag = f"{paste.name} 锡膏匹配 {copper.name} 独立闪光焊盘"
            if i in master_ids:tag += " + Pad Master精确匹配"
            openings.append((opening,tag))
            if i not in used:
                smt.append((pads[i],tag))
                if mask and mask.file_polarity=="negative" and visible(i):exposed_smt.append((pads[i],tag))
                used.add(i)
    note = "仅候选，未确认位号或实际装配。"
    if not mask or mask.file_polarity!="negative":
        note += "缺负极性阻焊开窗，未验证暴露。"
    elif len(exposed)!=len(dip):
        note += "部分插件焊盘未验证完整暴露，未用于波峰焊候选。"
    if any(f.approximate for f,_ in smt+dip+openings):
        note += "圆边裁剪近似。"
    if pad_master:note += f" Pad Master {len(pad_master.matched)}/{pad_master.count}精确匹配；不推断引脚或装配。"
    emit("evidence",f"SMT {len(smt)}，DIP {len(dip)}，未映射孔或开窗 {rejected}。"
         "需同面锡膏与唯一铜闪光、明确通孔跨度及 ComponentPad，过孔和未知孔排除。"+note,side)
    candidates[side] = [(f,"焊盘候选 "+tag) for f,tag in smt+dip]
    edge("smt_edge",side,smt,note)
    pair("mixed_pad",side,smt,dip,note)
    pair("dip_gap",side,dip,None,note)
    pair("hole_paste",side,holes,openings,note)
    selected = process.get("solder_side")
    if selected and selected != ("top" if side=="顶层" else "bottom"):
        return
    wave = "仅同面阻焊完整暴露的 PTH 焊盘。"
    wave += "已指定焊接面。" if selected else "未确认焊接面。"
    if "travel_deg" not in process:
        wave += "未提供过板方向。"
    wave += "未验证引脚、限高及载具开窗，不能判定真实桥连。"
    if exposed and (len(exposed)>1 or smt):
        # Only openings with full mask evidence are eligible on this face.
        pair("wave_gap",side,exposed,None,wave+" 插件相邻。")
        if smt:
            if exposed_smt:pair("wave_gap",side,exposed,exposed_smt,wave+" 插件与贴片相邻。")
    elif dip or selected:
        emit("wave_gap","需明确插件焊盘和相邻暴露焊盘、负极性阻焊图。"+wave,side)


def assembly_rows(board,data,public,bom,indexes,title):
    rules = data["rules"]
    rows = []
    process = rules.get("wave_gap",{})

    def emit(key,note,layer="",point=None,value=None):
        rule = rules.get(key)
        if not (rule.get("enabled") if rule else public):
            return
        limit = None if public or not rule or "未配置" in (
            rule["clause"].strip(),data["source"].strip(),data["version"].strip()) else rule["min_mm"]
        status = "待复核" if value is None else "未配置" if limit is None else "候选实测"
        if value is not None and (value<=0 or (limit is not None and value<limit)):
            status = "风险候选"
        clause = rule["clause"] if rule else "PCBA 名义几何，非 IPC 判定"
        if limit is not None:
            clause = f"{data['source']} / {clause}"
        rows.append((status,PCBA[key],value,limit,layer,point.x if point else None,
                     point.y if point else None,clause,note,"PCBA 本地",data["version"],title))

    try:
        from .copper import build_copper, CopperIndex, edge_minimum, GEOSException
    except ImportError:
        emit("evidence","缺几何依赖，未测量。")
        return rows
    outline = nominal_contours(board)

    def get(layer):
        if id(layer) not in indexes:
            indexes[id(layer)] = build_copper(layer)
        index = indexes[id(layer)]
        if index.error:
            raise ValueError(index.error)
        return index.features

    def edge(key,side,items,note):
        if not items:
            return
        if not outline or outline[2][0]:
            emit(key,"缺可靠闭合板框，微缝未用于装配测量。",side)
            return
        result,info = edge_minimum(outline,[(side,CopperIndex(f for f,_ in items))])
        if result:
            gap,_,p,*_ = result
            tag = next(label for f,label in items if f.point is p)
            emit(key,tag+"。含内轮廓，圆弧为折线近似，零含相交。"+note,side,p,gap)
        else:
            emit(key,info,side)

    def pair(key,side,left,right,note):
        result = minimum(left,right)
        if result:
            gap,p,a,b,q = result
            if key=="wave_gap" and "travel_deg" in process:
                angle = math.radians(process["travel_deg"])
                dx,dy = q.x-p.x,q.y-p.y
                along = abs(dx*math.cos(angle)+dy*math.sin(angle))
                across = abs(dy*math.cos(angle)-dx*math.sin(angle))
                note += (f"最近对定位点投影（板顶视角 {process['travel_deg']}°）"
                         f"沿过板方向 {along:.3f} mm，横向 {across:.3f} mm，主值为边缘净距。")
            emit(key,f"{a} ↔ {b} ({q.x:.4f}, {q.y:.4f}) mm。"+note,side,p,gap)

    bodies, candidates = {}, {}
    for side in ("顶层","底层"):
        try:
            _side(board,side,get,emit,pair,edge,process,candidates)
        except (ValueError,ArithmeticError,GEOSException) as exc:
            emit("evidence",str(exc),side)
    try:
        _bodies(board,bom,emit,pair,edge,bodies)
    except (ValueError,ArithmeticError,GEOSException) as exc:
        bodies.clear()
        emit("placement",str(exc))
    if public or "post" in data:
        from .dfm_post import measure
        measure(board,data,bodies,candidates,get,outline,rows,title)
    return rows
