"""ODB++Design 8.1 update 4 preview subset. See pp.23–26,35,62–68,138,164–188."""
import io
import math
import re
from dataclasses import replace

from .model import Aperture, Board, Draw, Flash, Layer, Point, Region, arc_points

PREVIEW = "ODB++Design 仅供预览，禁止生产和拼板导出"
COPPER = {"SIGNAL", "POWER_GROUND", "MIXED"}
COAT = {"SOLDER_MASK": "阻焊", "SOLDER_PASTE": "钢网", "SILK_SCREEN": "丝印"}
POL = {"P": "D", "N": "C"}
CW = {"Y": True, "N": False}


def check(ok, reason="图元格式错误"):
    if not ok:
        raise ValueError(reason)


def matrix(data):
    groups = {"STEP": {}, "LAYER": {}}
    names = set()
    check(len(data) <= 2 << 20, "矩阵超限")
    text = re.sub(r"(?m)^[ \t]*#.*$", "", data.decode("ascii"))
    records = re.compile(r"\b(\w+)\s*\{([^{}]*)\}")
    check(not records.sub("", text).strip(), "矩阵格式错误")
    for tag, body in records.findall(text):
        fields = {}
        for key, value in re.findall(r"(\w+)[ \t]*=[ \t]*([^\s{}]*)", body):
            check(key not in fields, "重复矩阵字段")
            fields[key] = value
        name = fields["NAME"].lower()
        pos = int(fields["COL" if tag == "STEP" else "ROW"])
        check(pos > 0 and pos not in groups[tag] and (tag, name) not in names
              and re.fullmatch(r"[\w+.-]+", name) and name not in {".", ".."}, "矩阵名称或序号无效")
        names.add((tag, name))
        groups[tag][pos] = name, fields
    steps, layers = (sorted(group.items()) for group in groups.values())
    check(steps and layers and len(names) <= 4096, "矩阵不完整或超限")
    return [v[0] for _, v in steps], layers


def units(data, default, notes, name):
    values = re.findall(rb"(?im)^[ \t]*UNITS\b([^\r\n]*)", data)
    if not values:
        if name:
            notes.add(f"{name} 缺少 UNITS，按规范采用 {default}")
        return default
    check(len(values) == 1 and re.fullmatch(rb"\s*=\s*(MM|INCH)\s*", values[0]), "UNITS 无效")
    return values[0].split(b"=")[1].strip().decode()


def number(s):
    n = float(s)
    check(math.isfinite(n))
    return n


def symbol(code, name, unit):
    scale = {"M": .001, "I": .0254}[unit]
    match = re.fullmatch(r"(r|s|rect|oval)([\d.]+)(?:x([\d.]+)(?:xr([\d.]+))?)?", name)
    if not match:
        return None
    kind, width, height, radius = match.groups()
    check(bool(height) == (kind in {"rect", "oval"}))
    w, h = number(width) * scale, number(height or width) * scale
    check(0 < min(w, h) and max(w, h) <= 500)
    if radius:
        r = number(radius) * scale
        check(kind == "rect" and 0 < r <= min(w, h) / 2 + .0001)
        r = min(r, w / 2, h / 2)
        a, b = w / 2 - r, h / 2 - r
        atoms = [("R", 2*a, h, 0, 0, 0), ("R", w, 2*b, 0, 0, 0)]
        atoms.extend(("C", 2*r, x, y, 0) for x in (-a, a) for y in (-b, b))
        return Aperture(code, "AM", w, h, macro_geometry=tuple(atoms))
    return Aperture(code, {"r": "C", "oval": "O"}.get(kind, "R"), w, h)


def orientation(args):
    mode = int(args[0])
    check(0 <= mode <= 9 and len(args) == (2 if mode >= 8 else 1))
    angle = number(args[1]) if mode >= 8 else (mode % 4) * 90
    # Clockwise in Y-up coordinates, then mirror across X. Symbols are X symmetric.
    return (angle if mode in (4, 5, 6, 7, 9) else -angle) % 360


def features(data, layer, default, notes, budget, profile=False):
    unit = units(data, default, notes, layer.name)
    scale = 25.4 if unit == "INCH" else 1
    symbols = {}
    order = bytearray()
    layer.native_paint_order = order
    contours = path = None
    pen = Aperture(10, "C", .05)

    def point(i):
        x, y = number(t[i]) * scale, number(t[i+1]) * scale
        check(max(abs(x), abs(y)) <= 2000, "坐标超限")
        return Point(x, y)

    declared = None
    count = 0
    for raw in io.BytesIO(data):
        check(len(notes) < 4096, "未知记录过多")
        budget[0] -= 1
        check(budget[0] >= 0 and len(raw) < 65536, "图元超限")
        t = raw.partition(b";")[0].decode("latin1").split()
        if not t:
            continue
        op = t[0]
        if op == "F":
            declared = int(t[1])
            continue
        if op in ("P", "L", "A", "S", "B", "T"):
            count += 1
        if op.startswith(("#", "@", "&", "ID=", "UNITS=")) or op == "UNITS":
            continue
        if op.startswith("$"):
            idx = int(op[1:])
            check(idx >= 0 and idx not in symbols and len(t) in (2, 3))
            symbols[idx] = symbol(idx, t[1], t[2] if len(t) == 3 else unit[0])
        elif op == "S":
            check(contours is None and len(t) == 3)
            contours = []
            polarity = POL[t[1]]
        elif op == "OB":
            check(contours is not None and path is None and len(t) == 4
                  and (t[3] == "I" or (contours and t[3] == "H")))
            path = [point(1)]
        elif op in ("OS", "OC"):
            arc = op == "OC"
            check(path and len(t) == (6 if arc else 3))
            end = point(1)
            center = point(3) if arc else None
            cw = CW[t[5]] if arc else False
            if profile:
                layer.draws.append(Draw(path[-1], end, pen, arc, cw, center))
                order.append(0)
            elif arc:
                points = arc_points(path[-1], end, center, cw)
                budget[0] -= len(points)
                path.extend(points[1:-1])
            path.append(end)
        elif op == "OE":
            check(path and len(path) >= 2 and path[0] == path[-1], "轮廓未闭合")
            contours.append(tuple(path))
            path = None
        elif op == "SE":
            check(contours and path is None)
            if not profile:
                layer.regions.append(Region(tuple(contours), polarity))
                order.append(2)
            else:
                check(polarity == "D")
            contours = None
        elif op in ("P", "L", "A"):
            check(contours is None and not profile)
            i = {"P": 3, "L": 5, "A": 7}[op]
            idx = int(t[i])
            ap = symbols.get(idx)
            if ap is None:
                notes.add(f"{layer.name} 未显示复合、缩放、未知或缺失符号 {idx}")
                continue
            polarity = POL[t[i+1]]
            if op == "P":
                angle = orientation(t[6:])
                layer.flashes.append(Flash(point(1), replace(ap, rotation=angle) if angle else ap, polarity))
                order.append(1)
            else:
                arc = op == "A"
                check(len(t) == (11 if arc else 8))
                if not ap.is_round and (arc or ap.macro_geometry):
                    notes.add(f"{layer.name} 未显示复杂笔形线弧")
                    continue
                layer.draws.append(Draw(point(1), point(3), ap, arc,
                                        CW[t[10]] if arc else False, point(5) if arc else None, polarity))
                order.append(0)
        else:
            check(contours is None, "未知曲面记录")
            notes.add(f"{layer.name} 未显示记录 {op[:30]}（文字、条码或未知图元）")
    check(contours is None, "曲面不完整")
    if declared is not None and declared != count:
        notes.add(f"{layer.name} F 声明 {declared}，识别到 {count} 条记录")


def parse_job(files):
    try:
        return build(files)
    except (LookupError, ValueError, OverflowError) as exc:
        raise ValueError(f"ODB++Design 数据无效 ({str(exc)[:240]})") from exc


def build(files):
    notes = {PREVIEW}
    budget = [3000000]
    steps, layers = matrix(files["matrix/matrix"])
    leaves = []
    for name in steps:
        header = files.get(f"steps/{name}/stephdr")
        check(header is not None or len(steps) == 1, "多步工程缺少 stephdr")
        if not re.search(rb"(?im)^\s*STEP-REPEAT\b", header or b""):
            leaves.append(name)
    check(len(leaves) == 1, "无法确定唯一单步，暂不支持整拼板或多个独立 step")
    step = leaves[0]
    base = f"steps/{step}/"
    label = f"ODB++ {step}（仅预览）"
    if len(steps) > 1:
        label = f"ODB++ 仅单步 {step}（非整拼板，仅预览）"
        notes.add(label)
    board = Board(name=label, preview_only_reason=PREVIEW)
    default = units(files.get("misc/info", b""), "INCH", notes, "")
    copper = [row for row, (_, f) in layers if f["TYPE"] in COPPER and f["CONTEXT"] == "BOARD"]
    levels = {name: i + 1 for i, name in enumerate(
        name for row, (name, _) in layers if row in copper)}
    known = set()
    for row, (name, f) in layers:
        key = base + "layers/" + name + "/features"
        known.add(key)
        typ = f["TYPE"]
        if f["CONTEXT"] != "BOARD" or typ not in COPPER | COAT.keys() | {"DRILL", "ROUT"}:
            notes.add(f"未显示 {name} ({typ})")
            continue
        if key not in files:
            notes.add(f"{name} 缺少 features")
            continue
        level = None
        if typ in COPPER:
            level = copper.index(row) + 1
            kind = "顶层线路" if level == 1 else "底层线路" if level == len(copper) else "内层线路"
        elif typ in COAT:
            side = "顶层" if copper and row < copper[0] else "底层" if copper and row > copper[-1] else ""
            kind = side + COAT[typ] if side else "其他"
            if not side:
                notes.add(f"{name} 无法确定表面，归入其他")
        else:
            kind = "钻孔" if typ == "DRILL" else "其他"
        layer = Layer(name, kind, display_name=name, copper_level=level)
        if typ == "DRILL" and copper:
            first = f.get("START_NAME", "").lower()
            last = f.get("END_NAME", "").lower()
            start = levels.get(first) if first else 1
            end = levels.get(last) if last else len(copper)
            if start and end and start < end:
                layer.drill_span = (start, end)
                outer = (start == 1) + (end == len(copper))
                layer.drill_depth = ("buried", "blind", "through")[outer]
            else:
                notes.add(f"{name} 未确定钻孔跨层")
        if f["POLARITY"] == "NEGATIVE":
            layer.negative = True
            notes.add(f"{name} 负片仅显示原始图形，未反相")
        else:
            check(f["POLARITY"] == "POSITIVE")
        features(files[key], layer, default, notes, budget)
        if layer.draws or layer.flashes or layer.regions:
            board.layers.append(layer)
    if any(k.startswith(base + "layers/") and k.endswith("/profile") for k in files):
        notes.add("未应用各层独立 profile 裁剪")
    if any(k.startswith(base + "layers/") and k.endswith("/features") and k not in known for k in files):
        notes.add("存在矩阵未列出的图层，未显示")
    if base + "profile" in files:
        outline = Layer("profile", "板框", display_name="profile")
        features(files[base + "profile"], outline, default, notes, budget, True)
        if outline.draws:
            board.layers.append(outline)
    else:
        notes.add("缺少 step profile")
    from .odb_components import associate_odb_placements
    try:
        associate_odb_placements(board,files,base,layers,notes,default_units=default)
    except (ValueError,OverflowError) as exc:
        notes.add("ODB++ component data not adopted: "+str(exc)[:120])
    from .odb_toeprints import associate_odb_toeprints
    try:
        associate_odb_toeprints(board,files,base,layers,notes,default_units=default)
    except (ValueError,OverflowError) as exc:
        notes.add("ODB++ toeprint records not adopted: "+str(exc)[:120])
    from .odb_pin_features import associate_pin_features
    try:
        associate_pin_features(board,files,base,layers,notes,default_units=default)
    except (ValueError,OverflowError) as exc:
        notes.add("ODB++ FID source feature records not adopted: "+str(exc)[:120])
    from .odb_smd_attributes import associate_smd_attributes
    associate_smd_attributes(board,files,base,layers,notes,default_units=default)
    from .odb_bom import associate_embedded_bom
    try:
        associate_embedded_bom(board,files,base,notes)
    except (ValueError,OverflowError) as exc:
        notes.add("ODB++ BOM data not adopted: "+str(exc)[:120])
    check(board.layers, "没有可显示图元 " + " ".join(sorted(notes)[:4]))
    check_render_cost(board)
    board.layers[0].warnings.extend(sorted(notes))
    return board


def check_render_cost(board):
    """Bound spatial index growth for unusually wide symbols and long strokes."""
    left = 4000000
    for layer in board.layers:
        for item in layer.flashes:
            left -= (2 + math.ceil(item.aperture.max_radius)) ** 2
        for item in layer.draws:
            pad = 2 + math.ceil(item.aperture.max_radius)
            if item.arc:
                radius = math.hypot(item.start.x - item.center.x, item.start.y - item.center.y)
                left -= (pad + math.ceil(radius)) ** 2
            else:
                left -= ((pad + math.ceil(abs(item.start.x - item.end.x) / 2))
                         * (pad + math.ceil(abs(item.start.y - item.end.y) / 2)))
        for region in layer.regions:
            xs = [p.x for ring in region.contours for p in ring]
            ys = [p.y for ring in region.contours for p in ring]
            left -= ((2 + math.ceil((max(xs) - min(xs)) / 2))
                     * (2 + math.ceil((max(ys) - min(ys)) / 2)))
        check(left >= 0, "渲染网格超限")
