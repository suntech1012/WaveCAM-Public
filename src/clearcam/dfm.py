"""Bounded checks on imported board geometry, in mm."""
import json
import math
from dataclasses import dataclass
from .clearance import _axis, clearance, hole_feature
from .model import Board, Draw, Point
from .measure import MeasuredHole
from pathlib import Path

from .dfm_pcba import PCBA, assembly_rows
from .annular import COPPER_KINDS, measure_annular_ring
from .measure import board_holes
from .dfm_nominal import serious_warnings, nominal_drill, nominal_contours, nominal_public_contours, nominal_edge_rows, copper_edge_measurement

PATH = Path(__file__).with_suffix(".json")
NAMES = dict(hole_edge="板外孔", hole_gap="孔间净距", ring="孔环", copper_edge="铜到板框")
EXTRA = dict(copper_gap="同层铜净距", mask_bridge="阻焊桥", layer_ring="分层孔环")
BASE = set(NAMES)
NAMES.update(EXTRA)
NAMES.update(PCBA)
HEAD = ("状态", "类型", "实测 mm", "限值 mm", "图层", "X mm", "Y mm", "条款", "说明", "来源", "版本", "预审等级")


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("重复键")
    return dict(items)


def load_rules(path=PATH):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    except (ValueError, RecursionError, OverflowError):
        raise ValueError("JSON 无效，请检查编码、语法及重复字段") from None

    def keys(obj, expected):
        if not isinstance(obj, dict) or set(obj) != set(expected):
            raise ValueError(f"字段必须为 {list(expected)}")

    post = isinstance(data,dict) and "post" in data
    keys(data, ("source", "version", "unit", "rules") + (("post",) if post else ()))
    if post:
        try:
            from .dfm_post import validate, GEOSException
        except ImportError:
            raise ValueError("后加工测量需要 Shapely 2.x") from None
        try:
            validate(data["post"])
        except (ValueError, TypeError, ArithmeticError, GEOSException):
            raise ValueError("后加工 JSON 无效，请检查字段、单位、面别、尺寸和多边形") from None
        if not all(isinstance(data[k],str) and data[k].strip() for k in ("source","version")):
            raise ValueError("来源或版本缺失")
    if not isinstance(data["rules"], dict) or not (set() if post else BASE) <= set(data["rules"]) <= set(NAMES):
        raise ValueError("规则项缺失或未知")
    if data["unit"] != "mm":
        raise ValueError("单位必须为 mm")
    for name, rule in data["rules"].items():
        fields = ("enabled", "min_mm", "clause")
        if name=="wave_gap" and isinstance(rule,dict) and "solder_side" in rule:
            fields += ("solder_side",)
            if rule["solder_side"] not in ("top","bottom"):
                raise ValueError("波峰焊面须为 top 或 bottom")
            if "travel_deg" in rule:
                fields += ("travel_deg",)
                angle = rule["travel_deg"]
                if type(angle) not in (int,float) or not 0 <= angle < 360:
                    raise ValueError("过板方向须为板顶视图逆时针 0 至小于 360 度")
        keys(rule, fields)
        v = rule["min_mm"]
        if type(rule["enabled"]) != bool or (v is not None and
                (type(v) not in (int, float) or v < 0 or not math.isfinite(v))):
            raise ValueError(f"{name} 开关或限值无效")
        for s in (rule["clause"], data["source"], data["version"]):
            if not isinstance(s, str) or not s.strip():
                raise ValueError("来源、版本和条款请填写文本或未配置")
    return data


def rectangle(board):
    layers = ([board.confirmed_dfm_profile] if board.confirmed_dfm_profile is not None else
              [l for l in board.layers if l.kind == "板框"])
    if len(layers) != 1:
        return
    l = layers[0]
    if ((l.file_function[:1] != ("profile",) and l is not board.confirmed_dfm_profile) or l.negative or serious_warnings(l) or
            l.regions or l.flashes or len(l.draws) != 4):
        return
    edges = set()
    xs, ys = set(), set()
    for d in l.draws:
        a, b = d.start, d.end
        if (d.arc or d.polarity != "D" or (a.x == b.x) == (a.y == b.y)
                or not all(map(math.isfinite, (a.x, a.y, b.x, b.y)))):
            return
        xs.update((a.x, b.x))
        ys.update((a.y, b.y))
        edges.add(frozenset(((a.x, a.y), (b.x, b.y))))
    if len(xs) == len(ys) == 2 and len(edges) == 4:
        return min(xs), max(xs), min(ys), max(ys)


def circles(layer):
    if layer.file_polarity not in ("", "positive"):
        return False
    try:
        layer.verified_paint_order()
    except ValueError:
        return False
    return (not (layer.negative or serious_warnings(layer) or layer.regions or layer.draws)
            and layer.flashes and all(
                f.polarity == "D" and (a := f.aperture).shape == "C"
                and not (a.hole or a.macro_geometry or a.macro_name or a.macro_parameters)
                and a.size_x > 0 and a.size_y in (None, a.size_x)
                and all(map(math.isfinite, (f.center.x, f.center.y, a.size_x, a.rotation)))
                for f in layer.flashes))


@dataclass
class Bore:
    layer: str
    hole: MeasuredHole
    bounds: tuple
    feature: object


class Review(ValueError):
    pass


class HoleContact(Review):
    def __init__(self,a,b):
        self.a,self.b=a,b
        super().__init__(f"孔重合或接触，{a.layer} ({a.hole.x:.6f}, {a.hole.y:.6f}) / "
                         f"{b.layer} ({b.hole.x:.6f}, {b.hole.y:.6f})")


def nearby(holes, margin):
    # Sweep along the wider dimension. Count even rejected strip candidates.
    axis = max((0, 2), key=lambda k: max(b.bounds[k] for b in holes)
               - min(b.bounds[k] for b in holes))
    other = 2-axis
    ordered = sorted(holes, key=lambda b: b.bounds[axis])
    visits = exact = 0
    for i, a in enumerate(ordered):
        for j in range(i+1, len(ordered)):
            b = ordered[j]
            if b.bounds[axis] > a.bounds[axis+1]+margin+1e-9:
                break
            visits += 1
            if visits > 500000:
                raise Review("扫描截断，超过 500000 个候选对")
            if (a.bounds[other] > b.bounds[other+1]+margin+1e-9 or
                    b.bounds[other] > a.bounds[other+1]+margin+1e-9):
                continue
            exact += 1
            if exact > 50000:
                raise Review("扫描截断，超过 50000 次精算")
            gap = clearance(a.feature, b.feature)["distance"]
            if not math.isfinite(gap):
                raise Review(f"孔距离不明，{a.layer} / {b.layer}")
            if gap <= 1e-9:
                raise HoleContact(a,b)
            yield a, b, gap


def collect(drills):
    if not drills or len(drills)>64 or sum(len(l.flashes)+len(l.draws) for l in drills)>10000:
        raise Review("缺钻孔或超过 64 钻孔层 / 10000 孔")
    holes = []
    spans = set()
    for i, layer in enumerate(drills, 1):
        name = f"{layer.name} #{i}"
        if layer.drill_span is not None:
            start, end = layer.drill_span
            spans.add((start, end))
            if start != 1 or end <= start or len(spans)>1:
                raise Review(f"{name} 通孔跨层不明确")
        if layer.drill_depth != "through" or layer.negative or serious_warnings(layer) or layer.regions:
            raise Review(f"{name} 需要明确通孔、无警告正片及无区域")
        for obj in (*layer.flashes, *layer.draws):
            a = obj.aperture
            if (a.macro_name or a.macro_geometry or a.hole or not math.isfinite(a.rotation)
                    or a.shape not in ("C","O","OBROUND")
                    or (a.shape=="C" and a.size_y not in (None,a.size_x))
                    or (isinstance(obj, Draw) and a.shape!="C")):
                raise Review(f"{name} 仅支持圆钻、长圆及圆刀直槽")
        measured = list(board_holes(Board(layers=[layer])))
        if not measured or len(measured)!=len(layer.flashes)+len(layer.draws):
            raise Review(f"{name} 空层、相连路由或未识别孔")
        for f,h in zip(layer.flashes, measured):
            if (h.center != (f.center.x,f.center.y)
                    or h.major != max(f.aperture.size_x, f.aperture.size_y_or_x)
                    or h.minor != min(f.aperture.size_x, f.aperture.size_y_or_x)):
                raise Review(f"{name} 孔与源图元不一致")
        for h in measured:
            if h.shape not in ("circle","slot") or not 0 < h.minor <= h.major:
                raise Review(f"{name} 无法确认孔轮廓")
            (x,y),(u,v) = _axis(h)
            r = h.minor/2
            bounds = (min(x,u)-r,max(x,u)+r,min(y,v)-r,max(y,v)+r)
            if not all(map(math.isfinite,bounds)):
                raise Review(f"{name} 坐标无效")
            holes.append(Bore(name,h,bounds,hole_feature(h)))
    # Validate the entire source before publishing any individual result.
    for _ in nearby(holes, 0):
        pass
    return holes


CLASS2 = "IPC-6012F 表3-7、§3.4.2、§3.5.3.1"
REVIEW2 = ("外层普通 PTH（未同时填孔和盖镀）破环角 ≤90°。"
           "线盘交界及成品须另行复核，非验收结论。")


def breakout(hole, layer, holes):
    """Exposed arc on the drill circumference, for isolated original circles."""
    eps = 1e-8
    r = hole.minor / 2

    def distance(p, q):
        return math.hypot(p.x-q.x, p.y-q.y)

    pads = [f for f in layer.flashes
            if distance(f.center, hole) <= f.aperture.size_x/2 + r + eps]
    if len(pads) != 1:
        raise Review("孔附近无唯一圆焊盘")
    pad, = pads
    R = pad.aperture.size_x / 2
    d = distance(pad.center, hole)
    if not eps < r or not d < R - eps or not math.isfinite(R+r):
        raise Review("无法可靠确认孔心及焊盘归属")
    if any(f is not pad and distance(f.center, pad.center) <= R+f.aperture.size_x/2+eps
           for f in layer.flashes) or any(
            b.hole is not hole and distance(b.hole, pad.center) <= R+b.hole.minor/2+eps
            for b in holes):
        raise Review("焊盘与其他铜或孔接触")
    if d+r < R-eps:
        return 0.0
    if d <= abs(R-r)+eps or d >= R+r-eps:
        raise Review("相切、孔覆盖焊盘或边界不明")
    # Half-angle about the ray pointing away from the land center.
    cosine = ((R-r)/d * ((R+r)/r) - d/r) / 2
    if not -1 < cosine < 1:
        raise Review("角度计算不稳定")
    return 2 * math.degrees(math.acos(cosine))


def analyze(board, data, *, grade=2, ordinary=False, bom=None, approved_hole_gap=None, approved_mask_bridge=None, approved_copper_gap=None, native_profile_inventory=None, native_profile_facts=None, native_profile_evidence=None):
    public = data["source"] == "IPC 刚性板预审"
    title = (f'Class {grade}' if grade in (1, 2, 3) else '未选等级') if public else '本地采购规则'
    screen = public and grade in (2, 3) and ordinary is True
    rows = []
    layers = board.layers
    drills = [l for l in layers if l.kind == "钻孔"]
    copper = [l for l in layers if l.kind in COPPER_KINDS]
    copper_count = sum(len(l.flashes)+len(l.draws)+len(l.regions) for l in copper)
    box = rectangle(board)
    drill = drills[0] if len(drills)==1 else None
    holes = error = hole_contact = None
    nominal_holes = None
    contour = None
    contour_note = ""
    contour_checked = False

    def emit(status, note, layer="", point=None, value=None):
        x, y = (point.x, point.y) if point else (None, None)
        if public and grade == 2 and key == "ring":
            note = REVIEW2 + note
        rows.append((status, NAMES[key], value, limit, layer, x, y,
                     rule["clause"], note, data["source"], data["version"], title))

    def check(value, layer, point, note):
        if key == "hole_edge" and value < 0 and not configured:
            emit("几何异常", note + "（非 IPC 数值）", layer, point, value)
        elif value is None or not math.isfinite(value):
            emit("待复核", note, layer, point)
        elif key == "ring" and screen:
            status = "警示" if value < limit - 1e-12 else "达到名义阈值"
            emit(status, "Class 3 外层普通 PTH，Gerber 名义筛查，非成品验收。" + note,
                 layer, point, value)
        elif not configured:
            emit("未配置", note, layer, point, value)
        else:
            status = "问题" if value < limit else "范围内未见异常"
            emit(status, note, layer, point, value)

    indexes = {}
    components = {}

    def geometry(layer):
        token = id(layer)
        if token not in components:
            if token not in indexes:
                indexes[token] = build_copper(layer)
            components[token] = Components(indexes[token])
        return components[token]

    rules = dict(data["rules"])
    if public:
        for name in EXTRA:
            rules.setdefault(name, dict(enabled=True, min_mm=None, clause="名义几何，非 IPC 判定"))
    for key, rule in rules.items():
        if key in PCBA:
            continue
        if not rule["enabled"]:
            continue
        if key == "hole_gap" and public and approved_hole_gap is not None:
            from .dfm_hole_limit import approved_hole_gap_rows
            rows.extend(approved_hole_gap_rows(board,approved_hole_gap,title))
            continue
        if key == "copper_gap" and public:
            try:
                from .dfm_copper_gap_limit import rows as copper_gap_rows
                copper_gap=copper_gap_rows(board,title,approved_copper_gap)
            except ImportError:
                limit = None
                emit("待复核", "专项几何组件不可用，需 Shapely 2.x；不作合格判定")
                continue
            if copper_gap is not None:
                rows.extend(copper_gap)
                continue
        if key == "mask_bridge" and public:
            try:
                from .dfm_mask_bridge import rows as bridge_rows
                bridge=bridge_rows(board,title,approved_mask_bridge)
            except ImportError:
                limit = None
                emit("待复核", "专项几何组件不可用，需 Shapely 2.x；不作合格判定")
                continue
            if bridge is not None:
                rows.extend(bridge)
                continue
        limit = None if public else rule["min_mm"]
        if (public and key=="hole_edge" and rule["min_mm"] is None
                and rule["clause"]=="矩形几何（非 IPC 数值）" and native_profile_inventory):
            from .dfm_cad_profile import hole_boundary_result
            proven=hole_boundary_result(board,native_profile_inventory,native_profile_facts,native_profile_evidence)
            if proven is not None:
                limit=0.0  # only an exact nominal outline containment boundary
                if not proven.get("rectangular", True):
                    rule=dict(rule,clause="真实闭合轮廓几何（非 IPC 数值）")
                emit(proven["status"],proven["note"],proven["layer"],proven["point"],proven["gap"])
                continue
        if key == "ring" and public:
            if grade == 2:
                rule = dict(rule, clause=CLASS2)
            if not screen:
                emit("待复核", "请确认普通圆形 PTH 及填孔、盖镀状态" if grade in (2, 3)
                     else "请按所选等级及采购文件复核孔环")
                continue
            if grade == 3:
                rule = dict(rule, clause="IPC-6012F 表3-7 Class 3 外层（非成品验收）")
            if (not drill or drill.drill_plated is not True or not drill.drill_span
                    or drill.file_function[:4] != ("plated", "1", str(drill.drill_span[1]), "pth")
                    or not circles(drill)):
                emit("待复核", "需单一原生 Plated PTH 圆钻层及明确跨度")
                continue
        configured = limit is not None and all(s.strip() != "未配置" for s in
                     (data["source"], data["version"], rule["clause"]))
        if key not in EXTRA and not configured and not (screen and key == "ring"):
            limit = None
            emit("未配置", "缺限值或标准信息，不作判定")
        if board.preview_only_reason:
            emit("待复核", "仅供预览")
            continue
        if key in EXTRA:
            if not configured:
                limit = None
            try:
                from shapely.errors import GEOSException
                from .copper import build_copper, Components
            except ImportError:
                emit("待复核", "需要 Shapely 2.x")
                continue
            try:
                if key == "layer_ring":
                    from .dfm_drill_report import review_drill_geometry,review_copper
                    _layer_rings(review_copper(board), review_drill_geometry(board), geometry, emit, check)
                else:
                    mask = key == "mask_bridge"
                    targets = [l for l in layers if l.kind in ("顶层阻焊", "底层阻焊")] if mask else copper
                    if not targets:
                        emit("待复核", "缺少阻焊层" if mask else "缺少铜层")
                    for layer in targets:
                        try:
                            _spacing(layer, targets, mask, geometry, emit, check)
                        except (ValueError, ArithmeticError, GEOSException) as exc:
                            emit("待复核", str(exc), layer.name)
            except (ValueError, ArithmeticError, GEOSException) as exc:
                emit("待复核", str(exc))
            continue
        if key != "copper_edge":
            if holes is None and error is None:
                try:
                    from .dfm_drill_report import review_drills
                    holes = collect(review_drills(board))
                except HoleContact as exc:
                    hole_contact=exc
                    error=str(exc)
                except (ValueError, ArithmeticError, TypeError) as exc:
                    error = str(exc) or "钻孔几何无效"
            if error:
                if key=="hole_gap" and hole_contact is not None:
                    a,b=hole_contact.a,hole_contact.b
                    gap=clearance(a.feature,b.feature)["distance"]
                    emit("待复核",error+"；已定位几何接触/近接触，需区分重复钻孔数据、设计开槽或真实异常。",
                         a.layer,a.hole,gap)
                    continue
                if public and not configured and key in ("hole_gap","hole_edge"):
                    if nominal_holes is None:
                        safe = nominal_drill(drills)
                        try:
                            nominal_holes = collect([safe]) if safe is not None else []
                        except (ValueError, ArithmeticError, TypeError):
                            nominal_holes = []
                    if nominal_holes and key == "hole_gap" and len(nominal_holes) >= 2:
                        ordered = sorted(nominal_holes,key=lambda b: b.hole.center)
                        upper = min(clearance(a.feature,b.feature)["distance"] for a,b in zip(ordered,ordered[1:]))
                        try:
                            a,b,gap = min(nearby(nominal_holes,upper),key=lambda p:p[2])
                            emit("未配置","最小机械孔间净距（二维名义值，不推定孔类型或层跨度）。",a.layer,a.hole,gap)
                            continue
                        except ValueError:
                            pass
                    if nominal_holes and key == "hole_edge":
                        if not contour_checked:
                            contour, contour_note = nominal_public_contours(board)
                            contour_checked = True
                        measured = nominal_edge_rows(contour,nominal_holes,(),"hole") if contour else None
                        if measured:
                            value,layer,point,count,closure = measured
                            caveat = f"轮廓有 {closure[0]} 处虚拟微缝闭合，最大 {closure[1]:.6f} mm；仅参考。" if closure[0] else ""
                            emit("未配置",f"{count} 个孔的最小轮廓净距（名义值，含圆弧/内轮廓；不判定通孔或合格）。"+caveat+contour_note,layer,point,value)
                            continue
                emit("待复核", error)
                continue
        if key == "hole_gap":
            if not configured:
                if len(holes) >= 2:
                    # An observed pair distance bounds the search for the minimum.
                    ordered = sorted(holes, key=lambda b: (b.hole.x, b.hole.y))
                    bound = min(clearance(a.feature, b.feature)["distance"]
                                for a, b in zip(ordered, ordered[1:]))
                    try:
                        a, b, gap = min(nearby(holes, bound), key=lambda pair: pair[2])
                        emit("未配置", f"最小机械净距，待采购限值。另一孔 {b.layer} ({b.hole.x}, {b.hole.y})",
                             a.layer, a.hole, gap)
                    except ValueError as exc:
                        emit("待复核", str(exc))
                continue
            if len(holes)<2:
                emit("不适用", "仅一个孔")
                continue
            count = 0
            try:
                for a,b,gap in nearby(holes, limit):
                    if gap < limit:
                        if count >= 5000:
                            raise Review("已截断，仅列前 5000 对问题")
                        emit("问题", f"另一孔 {b.layer} ({b.hole.x}, {b.hole.y})",
                             a.layer,a.hole,gap)
                        count += 1
                if not count:
                    emit("范围内未见异常", f"{len(holes)} 孔中未发现低于限值的孔对")
            except Review as exc:
                emit("待复核", str(exc))
        elif key.endswith("_edge"):
            complex_copper = key == "copper_edge" and (
                copper_count > 1500 or not all(map(circles, copper)))
            if public and not configured and (not box or complex_copper):
                if not contour_checked:
                    contour, contour_note = nominal_public_contours(board)
                    contour_checked = True
                if key == "copper_edge":
                    if not contour:
                        emit("待复核", "缺少可验证的闭合板框")
                        continue
                    measured, coverage = copper_edge_measurement(contour, copper, indexes)
                    if not measured and "含孔、参数宏或无效光圈" in coverage:
                        # Exact certified grammar only, isolated from strict indexes.
                        measured, coverage = copper_edge_measurement(contour, copper, nominal_certified_macros=True)
                    if not measured:
                        emit("待复核", coverage)
                        continue
                else:
                    measured = nominal_edge_rows(contour, holes or (), (), "hole") if contour else None
                    if measured:
                        coverage = f"已测 {measured[3]} 个孔。"
                if measured:
                    value,layer,point,count,closure = measured
                    caveat = f"轮廓有 {closure[0]} 处虚拟微缝闭合，最大 {closure[1]:.6f} mm；仅参考。" if closure[0] else ""
                    emit("未配置",coverage+"基于闭合轮廓的名义净距，含圆弧/内轮廓；不作合格判定。"+caveat+contour_note,layer,point,value)
                    continue
            if not box:
                emit("待复核", "需要唯一闭合矩形 Profile 板框")
                continue
            left, right, bottom, top = box
            if key == "hole_edge":
                for bore in holes:
                    x,u,y,v = bore.bounds
                    check(min(x-left,right-u,y-bottom,top-v), bore.layer,bore.hole,
                          "到框中心线的最小有向余量，负值越界")
                continue
            if not copper or len(copper)>64 or copper_count>1500 or not all(map(circles,copper)):
                emit("待复核", "需要纯圆正片铜层，最多 64 层 / 1500 图元")
                continue
            for layer in copper:
                for f in layer.flashes:
                    p = f.center
                    gap = min(p.x-left, right-p.x, p.y-bottom, top-p.y)-f.aperture.size_x/2
                    check(gap, layer.name, p, "到框中心线的最小有向余量，负值越界")
        elif not drill or not circles(drill) or drill.drill_plated is None:
            emit("待复核", "孔环仅支持单层明确镀性圆孔")
        elif drill.drill_plated is False and configured:
            emit("不适用", "明确非镀孔", drill.name)
        elif drill.drill_plated is False:
            continue
        elif not copper or copper_count>1500 or (not screen and not all(map(circles,copper))) or len(drill.flashes)*sum(len(l.flashes)+len(drill.flashes)
                                                   for l in copper) > 30000:
            emit("待复核", "缺铜层或超过孔环计算预算")
        else:
            for layer in copper:
                if screen:
                    limit = None
                    levels = {"顶层线路": 1, "底层线路": drill.drill_span[1]}
                    if (layer.kind not in levels or layer.copper_level != levels[layer.kind]
                            or sum(c.kind == layer.kind for c in copper) != 1):
                        emit("待复核", "仅适用明确且唯一的顶层或底层", layer.name)
                        continue
                if not circles(layer):
                    emit("待复核", "仅支持正片圆焊盘层", layer.name)
                    continue
                if screen and grade == 2 and sum(
                        c.copper_level == layer.copper_level for c in copper) != 1:
                    emit("待复核", "铜层层号不唯一", layer.name)
                    continue
                if screen and grade == 3:
                    limit = 0.050
                for bore, flash in zip(holes, drill.flashes):
                    result = measure_annular_ring(board, bore.hole, layer)
                    if screen and grade == 2:
                        try:
                            if result.distance is None:
                                raise Review(result.message)
                            angle = breakout(bore.hole, layer, holes)
                        except Review as exc:
                            emit("待复核", str(exc), layer.name, flash.center)
                        else:
                            if math.isclose(angle, 90, rel_tol=0, abs_tol=1e-10):
                                angle = 90.0
                            emit("警示" if angle > 90 else "待复核",
                                 f"Gerber 名义破环角 {angle:.12g}°", layer.name, flash.center)
                        continue
                    check(result.distance, layer.name, flash.center, result.message)
    if not board.preview_only_reason and (public or "post" in data or PCBA.keys() & rules.keys()):
        rows.extend(assembly_rows(board, data, public, bom, indexes, title))
    if any(l.file_function[:1]==("component",) for l in board.layers):
        from .dfm_x3_pins import evidence_rows
        rows.extend(evidence_rows(board,indexes))
    return rows


def _spacing(layer, targets, mask, geometry, emit, check):
    name = layer.name
    if mask:
        if sum(l.kind == layer.kind for l in targets) != 1:
            raise Review("同面多份阻焊文件，开窗范围不唯一")
        if layer.file_polarity != "negative":
            raise Review("需明确 FilePolarity,Negative 的开窗图；正极性阻焊材料图不能直接当开窗")
        note = "同面独立开窗之间的剩余阻焊桥。"
    else:
        if sum(l is layer for l in targets) != 1 or any(l is not layer and (
                (layer.copper_level is not None and l.copper_level == layer.copper_level)
                or (l.kind == layer.kind and layer.kind != "内层线路")) for l in targets):
            raise Review("同一铜层文件不唯一")
        note = "同层独立铜面之间的净距，无网表，不判异网短路。"
    comp = geometry(layer)
    if not comp.groups:
        raise Review("无可测剩余面")
    pair = comp.minimum()
    if mask and comp.merged:
        emit("待复核", note+"开窗接触或重叠，无法确认独立阻焊桥。", name,
             pair[1] if pair else None, pair[0] if pair else None)
    elif comp.approximate:
        emit("待复核", note+"圆边裁剪近似，连通性和临界值需复核。", name,
             pair[1] if pair else None, pair[0] if pair else None)
    elif pair is None:
        emit("不适用" if mask else "待复核", note+"仅一个连通面，无独立间距可测。", name)
    else:
        check(pair[0], name, pair[1], note)


def _layer_rings(copper, drills, geometry, emit, check):
    if drills and all(d.drill_plated is False for d in drills):
        for d in drills:
            emit("不适用", "非镀孔", d.name)
        return
    if not drills or not copper:
        raise Review("需钻孔和明确层号的铜层")
    levels = {}
    for layer in copper:
        n = layer.copper_level
        if type(n) is not int or n < 1 or n in levels:
            raise Review("铜层号缺失或重复")
        levels[n] = layer
    last = max(levels)
    if (last < 2 or last != len(levels) or levels[1].kind != "顶层线路"
            or levels[last].kind != "底层线路"
            or any(l.kind != "内层线路" for n,l in levels.items() if n not in (1,last))):
        raise Review("铜叠层不完整或层号与面别冲突")
    from .dfm_drill_report import straight_slots,verified_native_slots,native_mixed_through
    # All drilled shapes must remain in the contact/overlap check, even if
    # a particular unsupported slot cannot be measured for copper reserve.
    try:
        collect(drills)
        complete_holes=True
    except (ValueError,ArithmeticError,TypeError):
        complete_holes=False
    advisory_cache={}
    for drill in drills:
        if drill.drill_plated is False:
            emit("不适用", "非镀孔", drill.name)
            continue
        span = drill.drill_span
        round_ok=circles(drill)
        slot_ok=(complete_holes and straight_slots(drill) and
                 (verified_native_slots(drill,last) or
                  bool(drill.reported_drill_plating and drill.reported_drill_through)))
        if (drill.drill_plated is not True or not (round_ok or slot_ok) or not span
                or len(span) != 2 or any(type(v) is not int for v in span)
                or not 1 <= span[0] < span[1] <= last):
            emit("待复核", "需明确镀孔、层跨度和正片圆钻", drill.name)
            continue
        start, end = span
        depth, role = (("through","pth") if span == (1,last) else
                       ("blind","blind") if start == 1 or end == last else ("buried","buried"))
        native_mixed=(depth=="through" and native_mixed_through(drill,start,end))
        if (drill.drill_depth != depth or (drill.file_function and not native_mixed and
                drill.file_function[:4] != ("plated", str(start), str(end), role))):
            emit("待复核", "孔深、镀性或跨度冲突", drill.name)
            continue
        if (len(drill.flashes)+len(drill.draws))*(end-start+1) > 100000:
            emit("待复核", "分层孔环超过测量预算", drill.name)
            continue
        for n in range(start, end+1):
            layer = levels[n]
            label = f"{layer.name} / L{n} / {drill.name}"
            advisory=False
            try:
                comp = geometry(layer)
            except ValueError as exc:
                from .copper import build_copper,Components
                token=id(layer)
                if token not in advisory_cache:
                    candidate=build_copper(layer,advisory_retraces=True)
                    advisory_cache[token]=None
                    if not candidate.error and candidate.advisory_retraces:
                        try:advisory_cache[token]=Components(candidate)
                        except ValueError:pass
                comp=advisory_cache[token]
                if comp is None:
                    emit("待复核", str(exc), label)
                    continue
                advisory=True
            for flash in drill.flashes:
                gap, reason = comp.ring(flash)
                note = "分层圆孔最小名义余量，非 IPC 等级判定。"
                if advisory:
                    emit("待复核",note+"非法回桥精确消去候选（非有效生产铜面）；"+reason,label,flash.center,gap)
                elif reason:
                    emit("待复核", note+reason, label, flash.center, gap)
                else:
                    check(gap, label, flash.center, note)
            for slot in drill.draws:
                gap,reason=comp.slot_ring(slot)
                center=Point((slot.start.x+slot.end.x)/2,(slot.start.y+slot.end.y)/2)
                note="分层独立圆刀直槽最小名义余量，非圆孔 IPC 等级判定。"
                if advisory:
                    emit("待复核",note+"非法回桥精确消去候选（非有效生产铜面）；"+reason,label,center,gap)
                elif reason:
                    emit("待复核",note+reason,label,center,gap)
                else:
                    check(gap,label,center,note)
