"""ClearCAM panel assembly and review-file writers; geometry lives in panelplan."""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from .model import Aperture, Board, Draw, Flash, Layer, Point, Region
from .macro_export import is_macro, macro_record
from .parameter_macro import parameter_macro_record
from .macro_transform import transform_macro
from .panel_export_verify import verify_staged_layer
from .panelplan import MAX_BUILD_OBJECTS, PanelParams, PanelPlan, cell_transform, copper_stack_error, plan_panel

ARRAY_ENVELOPE_NAME = "panel_reference_envelope"


@dataclass(slots=True)
class PanelResult:
    board: Board
    params: PanelParams
    panel_bounds: tuple[float, float, float, float]
    plan: PanelPlan | None = None


# ---------------------------------------------------------------------------
# Primitive transforms
# ---------------------------------------------------------------------------

def _shift(p: Point | None, dx: float, dy: float) -> Point | None:
    return None if p is None else Point(p.x + dx, p.y + dy)


def _rot(p: Point | None, c: Point) -> Point | None:
    """180° rotation about c."""
    return None if p is None else Point(2 * c.x - p.x, 2 * c.y - p.y)


def _mirror(p: Point | None, cx: float) -> Point | None:
    return None if p is None else Point(2 * cx - p.x, p.y)


def _map_draw(draw: Draw, fn, flip_arc: bool = False) -> Draw:
    clockwise = (not draw.clockwise) if (flip_arc and draw.arc) else draw.clockwise
    return replace(draw, start=fn(draw.start), end=fn(draw.end),
                   center=fn(draw.center) if draw.center else None, clockwise=clockwise)


def transform_layer(layer: Layer, fn, flip_arc: bool = False, swap_polarity: bool = False) -> Layer:
    """Apply point-map `fn` to every primitive of a layer."""
    def draw_fn(d: Draw) -> Draw:
        mapped = _map_draw(d, fn, flip_arc)
        if swap_polarity:
            mapped = replace(mapped, polarity="C" if d.polarity == "D" else "D")
        return mapped

    def flash_fn(f: Flash) -> Flash:
        mapped = replace(f, center=fn(f.center))
        return replace(mapped, polarity="C" if f.polarity == "D" else "D") if swap_polarity else mapped

    def region_fn(r: Region) -> Region:
        mapped = replace(r, contours=tuple(tuple(fn(p) for p in contour) for contour in r.contours))
        return replace(mapped, polarity="C" if r.polarity == "D" else "D") if swap_polarity else mapped

    return replace(layer,
                   draws=[draw_fn(d) for d in layer.draws],
                   flashes=[flash_fn(f) for f in layer.flashes],
                   regions=[region_fn(r) for r in layer.regions],
                   render_cache=None, sim_cache=None, sim_material_cache=None,
                   _bounds_snapshot=None, warnings=list(layer.warnings))


def translate_layer(layer: Layer, dx: float, dy: float) -> Layer:
    return transform_layer(layer, lambda p: _shift(p, dx, dy))


# Top/bottom layer-kind swap used by 倒扣 (alternating rotated cells).
SIDE_SWAP = {
    "顶层线路": "底层线路", "底层线路": "顶层线路",
    "顶层阻焊": "底层阻焊", "底层阻焊": "顶层阻焊",
    "顶层丝印": "底层丝印", "底层丝印": "顶层丝印",
    "顶层钢网": "底层钢网", "底层钢网": "顶层钢网",
    "顶层焊盘": "底层焊盘", "底层焊盘": "顶层焊盘",
}


def flip_layer_sides(layer: Layer) -> Layer:
    """Re-label a rotated cell's layers: what was top is now bottom."""
    return replace(layer, kind=SIDE_SWAP.get(layer.kind, layer.kind),
                   display_name="", warnings=list(layer.warnings))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _layer_by_kind(board: Board, kinds: set[str]) -> Layer | None:
    for layer in board.layers:
        if layer.kind in kinds:
            return layer
    return None


def _rect_region(left: float, bottom: float, right: float, top: float) -> Region:
    return Region(contours=((Point(left, bottom), Point(right, bottom),
                             Point(right, top), Point(left, top)),))


def _circle_aperture(code: int, diameter: float) -> Aperture:
    return Aperture(code, "C", diameter)


def _layer(name: str, kind: str) -> Layer:
    return Layer(name=name, kind=kind)


# Aperture codes reserved for generated geometry (>= 1000 so they never clash).
AP_COPPER_EDGE = 1000
AP_VCUT = 1001
AP_ROUTER = 1002
AP_MOUSE_BITE = 1003
AP_TOOLING = 1004
AP_FIDUCIAL_COPPER = 1005
AP_FIDUCIAL_MASK = 1006


def _point_map(box, dx, dy, alternate, mode):
    """First transform around the SOURCE centre, then translate exactly once."""
    sx, sy, ox, oy = cell_transform(box, dx, dy, alternate, mode)
    return lambda pt: Point(sx*pt.x + ox, sy*pt.y + oy), sx, sy


RECTANGULAR_APERTURES = frozenset({"R", "RECT", "O", "OBROUND"})
ORIENTED_APERTURES = RECTANGULAR_APERTURES | {"P"}


def _aperture_map(ap: Aperture, sx: int, sy: int) -> Aperture:
    shape = ap.shape.upper()
    if sx == sy == 1:
        return ap
    if is_macro(ap):
        # Unsupported cases remain export-blocked by the planner; leave their
        # source representation intact for the preview only.
        return transform_macro(ap,sx,sy) or ap
    if shape in RECTANGULAR_APERTURES:
        # Rectangle and obround are centrally symmetric. Reflecting either
        # axis reverses the angle modulo 180; a half-turn preserves the shape.
        return replace(ap, rotation=(-ap.rotation if sx != sy else ap.rotation) % 180)
    if shape == "P":
        angle = (180-ap.rotation if sy == 1 else -ap.rotation if sx == 1 else ap.rotation+180)
        return replace(ap, rotation=angle % 360)
    return ap


def _mechanical_layers(plan: PanelPlan) -> list[Layer]:
    """Build generated mechanics from the plan alone. Never include input layers."""
    layers = []
    # Rails are laminate geometry, not blanket solder mask openings, copper or paste.
    if plan.rails:
        rail = _layer("panel_rails", "其他")
        rail.regions.extend(_rect_region(*box) for box in plan.rails)
        layers.append(rail)
    array_reference = plan.array_reference_only
    outline = (_layer(ARRAY_ENVELOPE_NAME, "其他") if array_reference
               else _layer("panel_outline", "板框"))
    edge = _circle_aperture(AP_COPPER_EDGE, 0.1)
    if plan.route_proof:
        outer = plan.route_proof.contours[0]
        outline.draws.extend(Draw(a,b,edge) for a,b in zip(outer, outer[1:]+outer[:1]))
    else:
        outline.draws.extend(Draw(a,b,edge) for a,b in _rect_segments(*plan.panel))
    layers.append(outline)
    for name, pen in (("vcut", _circle_aperture(AP_VCUT, 0.1)),
                      ("route", _circle_aperture(AP_ROUTER, plan.cut_width))):
        toolpath = _layer("panel_"+name, "其他")
        toolpath.draws.extend(Draw(a,b,pen) for a,b,k in plan.cuts if k == name)
        if toolpath.object_count:
            layers.append(toolpath)
    if plan.tooling or plan.bites:
        holes = Layer(name="panel_drill", kind="钻孔", drill_plated=False, drill_depth="through")
        for coords, code, dia in ((plan.tooling, AP_TOOLING, plan.tooling_diameter),
                                  (plan.bites, AP_MOUSE_BITE, plan.bite_diameter)):
            pen = _circle_aperture(code, dia)
            holes.flashes.extend(Flash(pt,pen) for pt in coords)
        layers.append(holes)
    return layers


def build_panel(board: Board, params: PanelParams) -> PanelResult:
    """Build directly into physical destination layers (no temporary mapped layers)."""
    if params.alternate in {"flip_x", "flip_y", "column", "row"} and any(
            l.drill_depth in {"blind", "buried", "unknown"} for l in board.layers):
        raise ValueError("含盲埋孔或未确认钻孔跨度，暂不支持换面拼板；可选同面排列")
    if not board.preview_only_reason:
        from .panel_drills import split_native_through_drills
        prepared=[]
        drill_block=""
        for source in board.layers:
            if source.file_function[:1]==("mixedplating",) or source.native_drill_function:
                split=split_native_through_drills(board,source)
                if split is None:
                    prepared.append(source)
                    drill_block="原生钻孔镀性、用途或跨层未通过拆分复核，禁止保真生产导出"
                else:
                    prepared.extend(split)
            else:prepared.append(source)
        board=replace(board,layers=prepared,production_export_reason="；".join(
            filter(None,(board.production_export_reason,drill_block))))
    plan = plan_panel(board, params)
    if plan.object_estimate > MAX_BUILD_OBJECTS:
        raise ValueError("完整拼板超出 200 万图元上限，请减小阵列数量")
    layers = []
    sequences = {}
    incomplete = ""
    for src in board.layers:
        try:
            order = src.verified_paint_order()
        except ValueError as error:
            order = None
            incomplete = incomplete or str(error)
        if order is None and src.paint_order_required():
            incomplete = incomplete or f"{src.name} 缺少混合极性的原始光绘顺序，不能保真导出"
        sequences[id(src)] = order
    capture_order = any(order is not None for order in sequences.values())
    # Keep every file even if two inputs share a basename. An alternated cell
    # joins a matching opposite layer when unambiguous, never overwrites it.
    originals = [replace(src, draws=[], flashes=[], regions=[], render_cache=None,
                         reported_drill_plating={}, reported_drill_through=False,
                         native_drill_plating=dict(src.native_drill_plating) if src.native_drill_dialect=="wavecam_single" else {},
                         native_drill_function=dict(src.native_drill_function) if src.native_drill_dialect=="wavecam_single" else {},
                         native_drill_dialect=src.native_drill_dialect if src.native_drill_dialect=="wavecam_single" else "",
                         sim_cache=None, sim_material_cache=None, _bounds_snapshot=None,
                         display_name="", warnings=list(src.warnings),
                         native_paint_order=bytearray() if capture_order else None) for src in board.layers]
    layers.extend(originals)
    opposite = {}
    for src, dest in zip(board.layers, originals):
        targets = [x for x in originals if x.kind == SIDE_SWAP.get(src.kind)]
        if len(targets) == 1:
            opposite[id(src)] = targets[0]
    cells = [(*_point_map(plan.unit, dx, dy, alt, params.alternate),
              alt and params.alternate not in ("turn_x", "turn_y"))
             for dx, dy, alt in plan.cells]
    for src, default in zip(board.layers, originals):
        src_order = sequences[id(src)]
        if capture_order and src_order is None:
            src_order = b"\x00"*len(src.draws) + b"\x01"*len(src.flashes) + b"\x02"*len(src.regions)
        for fn, sx, sy, flip in cells:
            target = default
            if flip and src.kind in SIDE_SWAP:
                if id(src) not in opposite:
                    other = _layer(src.name, SIDE_SWAP[src.kind])
                    other.warnings = list(src.warnings)
                    other.negative = src.negative
                    if capture_order:
                        other.native_paint_order = bytearray()
                    layers.append(other)
                    opposite[id(src)] = other
                target = opposite[id(src)]
            if src_order is not None:
                target.native_paint_order.extend(src_order)
            # Each primitive list retains order within its type. A reflection
            # reverses arc handedness. A half-turn does not.
            cache = {}
            def aperture(ap):
                if sx == sy == 1 or (ap.shape.upper() not in ORIENTED_APERTURES and not is_macro(ap)):
                    return ap
                if ap not in cache:
                    cache[ap] = _aperture_map(ap, sx, sy)
                return cache[ap]
            target.draws.extend(
                Draw(fn(d.start), fn(d.end), aperture(d.aperture), d.arc,
                     not d.clockwise if d.arc and sx*sy < 0 else d.clockwise,
                     fn(d.center) if d.center else None, d.polarity) for d in src.draws)
            target.flashes.extend(Flash(fn(f.center), aperture(f.aperture), f.polarity)
                                  for f in src.flashes)
            target.regions.extend(Region(tuple(tuple(fn(p) for p in contour)
                                                for contour in reg.contours), reg.polarity)
                                  for reg in src.regions)

    layers = [layer for layer in layers if layer.object_count]
    # A failed irregular route has no corroborated panel outline. Do not
    # introduce a fictitious rectangular profile, even in a blocked build.
    if plan.profile.rectangular or plan.array_reference_only or plan.route_proof:
        layers.extend(_mechanical_layers(plan))
    if plan.fiducials:
        for kind, name, code, diameter in (
            ("顶层线路", "fiducial_copper", AP_FIDUCIAL_COPPER, plan.fiducial_diameter),
            ("顶层阻焊", "fiducial_mask", AP_FIDUCIAL_MASK, plan.fiducial_mask_diameter),
        ):
            dest = next((x for x in layers if x.kind == kind), None)
            if dest is None:
                dest = _layer(name,kind)
                layers.append(dest)
            ap = _circle_aperture(code, diameter)
            dest.flashes.extend(Flash(pt,ap) for pt in plan.fiducials)
            if dest.native_paint_order is not None:
                dest.native_paint_order.extend(b"\x01" * len(plan.fiducials))

    for dest in layers:
        if dest.native_paint_order is not None:
            dest.native_paint_order = bytes(dest.native_paint_order)
    result = Board(name=f"{board.name}_panel", layers=layers)
    for n, (fn, sx, sy, flip) in enumerate(cells, 1):
        for component in board.components:
            point = fn(Point(component.x, component.y))
            angle = component.rotation
            if sx == -1:
                angle = 180 - angle
            if sy == -1:
                angle = -angle
            side = component.side
            if flip:
                side = {"top":"bottom", "bottom":"top"}.get(side, side)
            result.components.append(replace(component, refdes=f"{component.refdes}@{n}",
                                             x=point.x, y=point.y, rotation=angle % 360, side=side))
    result.preview_only_reason = board.preview_only_reason or incomplete
    result.production_export_reason = board.production_export_reason
    return PanelResult(result, replace(params), plan.panel, plan)


def _rect_segments(l: float, b: float, r: float, t: float):
    corners = (Point(l, b), Point(r, b), Point(r, t), Point(l, t))
    return [(corners[i], corners[(i + 1) % 4]) for i in range(4)]


# ---------------------------------------------------------------------------
# Writers (RS-274X Gerber + Excellon)
# ---------------------------------------------------------------------------

# Format: 4 integer / 6 decimal digits, mm, leading zeros kept, trailing omitted.
FS_INT, FS_DEC = 4, 6


def _fmt(value: float) -> str:
    scaled = int(round(value * 10 ** FS_DEC))
    sign = "-" if scaled < 0 else ""
    return f"{sign}{abs(scaled):0{FS_INT + FS_DEC}d}"


def _fmt_trailing(value: float, decimals: int = FS_DEC) -> str:
    """Trailing-zero suppressed number: 1.2345 -> '1.2345', 0.5 -> '.5'."""
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    if text.startswith("0."):
        text = text[1:]
    elif text.startswith("-0."):
        text = "-" + text[2:]
    return text or "0"


def _rectangular_angle(ap: Aperture, layer: Layer) -> float:
    """Symmetric rectangle/obround angle at the writer's stated precision."""
    if not isfinite(ap.rotation):
        raise ValueError(f"{layer.name} 有非法光圈旋转角度，未导出")
    return round(ap.rotation % 180, FS_DEC) % 180


def _rectangle_macro(ap: Aperture, angle: float, layer: Layer) -> list[str]:
    """Write a centered Gerber outline (primitive 4), not an unrotated ADD R.

    Quantize each full width at the standard output precision, then use one
    more decimal for the half-width to avoid losing an odd last digit.
    """
    w, h = round(ap.size_x, FS_DEC), round(ap.size_y_or_x, FS_DEC)
    if ap.hole or not all(isfinite(v) and v >= .001 for v in (w, h)):
        raise ValueError(f"{layer.name} 含无法保真写回的旋转矩形光圈（有孔或尺寸无效），未导出")
    name = f"PanelRectD{ap.code}"
    x, y = _fmt_trailing(w / 2, FS_DEC + 1), _fmt_trailing(h / 2, FS_DEC + 1)
    coords = ",".join((f"-{x},-{y}", f"{x},-{y}", f"{x},{y}", f"-{x},{y}", f"-{x},-{y}"))
    return [f"%AM{name}*4,1,4,{coords},{_fmt_trailing(angle)}*%", f"%ADD{ap.code}{name}*%"]


def write_gerber(layer: Layer, path: str | Path, function: str = "Copper,L1,Top") -> None:
    """Write a Layer as an RS-274X Gerber file (mm, 4.6 format, X2 attributes)."""
    apertures: dict[Aperture, Aperture] = {}
    used: list[Aperture] = []

    def code_for(aperture: Aperture) -> int:
        if aperture in apertures:
            return apertures[aperture].code
        # Re-number generated apertures sequentially starting from 10.
        new_code = 10 + len(used)
        apertures[aperture] = replace(aperture, code=new_code)
        used.append(apertures[aperture])
        return new_code

    lines: list[str] = [
        "G04 ClearCAM Gerber Viewer panel export*",
        "%FSLAX46Y46*%",
        "%MOMM*%",
        "%LPD*%",
        f"%TF.FileFunction,{function}*%",
        "G75*",
        "G01*",
    ]
    body: list[str] = []
    current: int | None = None

    def emit_d(code: int) -> None:
        nonlocal current
        if current != code:
            body.append(f"D{code}*")
            current = code

    def draw_path(d: Draw) -> None:
        if is_macro(d.aperture):
            raise ValueError(f"{layer.name} 含使用自定义光圈绘制的线/弧，未导出")
        if (d.aperture.shape.upper() in RECTANGULAR_APERTURES
                and _rectangular_angle(d.aperture, layer)):
            raise ValueError(f"{layer.name} 含用旋转矩形或长圆光圈绘制的线/弧，当前不能保真导出")
        code = code_for(d.aperture)
        emit_d(code)
        if d.arc and d.center is not None:
            offset_i = d.center.x - d.start.x
            offset_j = d.center.y - d.start.y
            body.append(f"X{_fmt(d.start.x)}Y{_fmt(d.start.y)}D02*")
            body.append(f"G0{2 if d.clockwise else 3}X{_fmt(d.end.x)}Y{_fmt(d.end.y)}I{_fmt(offset_i)}J{_fmt(offset_j)}D01*")
            body.append("G01*")
        else:
            body.append(f"X{_fmt(d.start.x)}Y{_fmt(d.start.y)}D02*")
            body.append(f"X{_fmt(d.end.x)}Y{_fmt(d.end.y)}D01*")

    polarity = "D"
    for item in _ordered(layer):
        kind, obj = item
        if kind == "draw":
            if obj.polarity != polarity:
                polarity = obj.polarity
                body.append(f"%LP{polarity}*%")
            draw_path(obj)
        elif kind == "flash":
            if obj.polarity != polarity:
                polarity = obj.polarity
                body.append(f"%LP{polarity}*%")
            code = code_for(obj.aperture)
            emit_d(code)
            body.append(f"X{_fmt(obj.center.x)}Y{_fmt(obj.center.y)}D03*")
        else:  # region
            if obj.polarity != polarity:
                polarity = obj.polarity
                body.append(f"%LP{polarity}*%")
            contours = [contour for contour in obj.contours if len(contour) >= 3]
            if not contours:
                raise ValueError(f"{layer.name} 存在无效区域，未导出")
            body.append("G36*")
            for contour in contours:
                body.append(f"X{_fmt(contour[0].x)}Y{_fmt(contour[0].y)}D02*")
                for point in contour[1:]:
                    body.append(f"X{_fmt(point.x)}Y{_fmt(point.y)}D01*")
                if contour[-1] != contour[0]:
                    body.append(f"X{_fmt(contour[0].x)}Y{_fmt(contour[0].y)}D01*")
            body.append("G37*")
    # Aperture definitions must precede the body; they are emitted now that the
    # set of used apertures is known.
    for aperture in used:
        shape = aperture.shape.upper()
        if is_macro(aperture):
            proof=parameter_macro_record(aperture)
            if proof:
                record,args=proof
                name=f"PanelVerifiedD{aperture.code}"
                lines.extend((f"%AM{name}*{record}*%", f"%ADD{aperture.code}{name},{args}*%"))
                continue
            record = macro_record(aperture)
            if record is None:
                raise ValueError(f"{layer.name} 含暂不支持的光圈（自定义光圈未验证可保真写回），未导出")
            name = f"PanelPolygonD{aperture.code}"
            lines.extend((f"%AM{name}*{record}*%", f"%ADD{aperture.code}{name}*%"))
            continue
        size = _fmt_trailing(aperture.size_x)
        if shape in RECTANGULAR_APERTURES:
            angle = _rectangular_angle(aperture, layer)
            if angle and shape in {"R", "RECT"}:
                lines.extend(_rectangle_macro(aperture, angle, layer))
                continue
            if angle:
                raise ValueError(f"{layer.name} 含无法保真写回的旋转长圆光圈，未导出")
            size += f"X{_fmt_trailing(aperture.size_y_or_x)}"
            shape = shape[0]
        elif shape == "P" and 3 <= aperture.polygon_vertices <= 12:
            size += f"X{aperture.polygon_vertices}X{_fmt_trailing(aperture.rotation)}"
        elif shape != "C":
            raise ValueError(f"{layer.name} 含暂不支持的光圈 {shape}，已停止导出，避免替换成圆形")
        if aperture.hole:
            size += f"X{_fmt_trailing(aperture.hole)}"
        lines.append(f"%ADD{aperture.code}{shape},{size}*%")
    lines.extend(body)
    lines.append("M02*")
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")


def _ordered(layer: Layer):
    """Yield Gerber exposures in native order; use grouping only when commutative."""
    groups = (layer.draws, layer.flashes, layer.regions)
    names = ("draw", "flash", "region")
    order = layer.verified_paint_order()
    if order is None:
        if layer.paint_order_required():
            raise ValueError(f"{layer.name} 缺少混合极性的原始光绘顺序，不能保真导出")
        for name, seq in zip(names, groups):
            for obj in seq:
                yield name, obj
        return
    indexes = [0, 0, 0]
    for kind in order:
        idx = indexes[kind]
        yield names[kind], groups[kind][idx]
        indexes[kind] = idx + 1


def write_excellon(layer: Layer, path: str | Path, *, generated_span: tuple[int, int] | None = None) -> None:
    """Write drill hits, round-tool slots, and known plating metadata."""
    if layer.drill_depth in {"blind", "buried", "unknown"}:
        raise ValueError(f"{layer.name} 的钻孔跨度无法写回，未导出")
    if layer.regions or any(obj.aperture.shape != "C" for seq in
                            (layer.draws, layer.flashes) for obj in seq):
        raise ValueError(f"{layer.name} 含不支持的钻孔图形，未导出")
    tools = {}
    for seq in (layer.flashes, layer.draws):
        for obj in seq:
            tools.setdefault(obj.aperture.size_x, 1+len(tools))
    lines = ["M48"]
    name = layer.name.lower()
    plated = layer.drill_plated
    if plated is None:
        if name == "panel_drill" or "npth" in name or "non_plated" in name:
            plated = False
        elif "pth" in name:
            plated = True
    if plated is not None:
        lines.append(";TYPE=PLATED" if plated else ";TYPE=NON_PLATED")
        # The XNC fabrication role preserves known plating on reimport. Do
        # not invent a span for legacy holes whose original physical span is
        # unspecified. Only this job's newly generated through holes get it.
        span = generated_span if name == "panel_drill" else layer.drill_span
        if span is not None and (name == "panel_drill" or layer.drill_depth == "through"):
            first, last = span
            if 1 <= first < last <= 9999:
                role, suffix = ("Plated", "PTH") if plated else ("NonPlated", "NPTH")
                lines.append(f";#@! TF.FileFunction,{role},{first},{last},{suffix}")
    lines.append("METRIC,TZ,000.000")
    purpose=None
    if layer.native_drill_dialect=="wavecam_single":
        used={o.aperture.code for o in layer.flashes+layer.draws}
        kinds={layer.native_drill_function.get(k) for k in used}
        if (len(kinds)!=1 or not kinds <= {"via","component"} or type(plated) is not bool
                or any(layer.native_drill_plating.get(k) is not plated for k in used)
                or layer.drill_depth!="through" or not layer.drill_span):
            raise ValueError("原生钻孔已拆分但镀性/用途/跨度不完整")
        purpose=next(iter(kinds))
        if purpose=="via" and not plated:raise ValueError("NPTH 不能声明 ViaDrill")
        lines.append(";#@! TF.GenerationSoftware,WaveCAM,WaveCAM,1.5.0")
    elif layer.file_function[:1]==("mixedplating",):
        raise ValueError("未验证拆分的混合镀性钻孔不能导出")
    for dia,n in tools.items():
        if purpose:
            role="Plated,PTH" if plated else "NonPlated,NPTH"
            lines.append(f";#@! TA.AperFunction,{role},{'ViaDrill' if purpose=='via' else 'ComponentDrill'}")
        lines.append(f"T{n:02d}C{dia:.6f}")
    lines.extend(["%", "G90", "G05"])
    current = None
    for seq in (layer.flashes, layer.draws):
        for obj in seq:
            tool = tools[obj.aperture.size_x]
            if tool != current:
                lines.append(f"T{tool:02d}")
                current = tool
            if isinstance(obj, Flash):
                lines.append(f"X{obj.center.x:.6f}Y{obj.center.y:.6f}")
                continue
            lines.append(f"G00X{obj.start.x:.6f}Y{obj.start.y:.6f}")
            lines.append("M15")
            command, offset = "G01", ""
            if obj.arc and obj.center:
                command = "G02" if obj.clockwise else "G03"
                offset = f"I{obj.center.x-obj.start.x:.6f}J{obj.center.y-obj.start.y:.6f}"
            lines.extend([f"{command}X{obj.end.x:.6f}Y{obj.end.y:.6f}{offset}",
                          "M16", "G05"])
    lines.extend(["M30", ""])
    Path(path).write_text("\n".join(lines), encoding="ascii")


FUNCTION_BY_KIND = {
    "顶层线路": "Copper,L1,Top", "底层线路": "Copper,L2,Bot",
    "内层线路": "Copper,L2,Inr", "顶层阻焊": "Soldermask,Top", "底层阻焊": "Soldermask,Bot",
    "顶层丝印": "Legend,Top", "底层丝印": "Legend,Bot", "顶层钢网": "Paste,Top",
    "底层钢网": "Paste,Bot", "板框": "Profile,NP", "钻孔": "Drill,NP",
}

FILE_CODES = {"顶层线路":"copper_top", "底层线路":"copper_bot", "内层线路":"inner_copper",
              "顶层阻焊":"mask_top", "底层阻焊":"mask_bot", "顶层丝印":"silk_top",
              "底层丝印":"silk_bot", "顶层钢网":"paste_top", "底层钢网":"paste_bot",
              "顶层焊盘":"pads_top", "底层焊盘":"pads_bot", "板框":"unit_outline"}


def _file_function(kind: str) -> str:
    return FUNCTION_BY_KIND.get(kind, "Other,Review")


def _safe_name(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in name)


def _export_basename(layer: Layer, i: int):
    if layer.name in {"panel_route", "panel_vcut", "panel_rails", "panel_drill",
                      "panel_outline", ARRAY_ENVELOPE_NAME, "fiducial_mask", "fiducial_copper"}:
        return layer.name
    if layer.kind == "钻孔":
        return f"{i:02d}_{_safe_name(Path(layer.name).stem)[:90]}"
    if layer.kind in FILE_CODES:
        return f"{FILE_CODES[layer.kind]}_{i:02d}"
    return f"{i:02d}_{_safe_name(layer.name)[:90]}"


def _file_sha256(path: Path) -> str:
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_panel(result: PanelResult, directory: str | Path) -> list[Path]:
    """Stage every layer before publishing. Never overwrite a previous export."""
    if result.board.preview_only_reason or result.board.production_export_reason:
        raise ValueError(result.board.preview_only_reason or result.board.production_export_reason)
    if reason := getattr(result.plan, "export_block_reason", ""):
        raise ValueError(reason)
    if result.params.alternate in {"flip_x", "flip_y", "column", "row"} and any(
            x.kind == "内层线路" for x in result.board.layers):
        raise ValueError("内层叠序未确认，不能导出多层板换面拼板；可用同面 180° 旋转")
    layers = result.board.layers
    if reason := copper_stack_error(layers):
        raise ValueError(reason)
    array_reference = (result.params.separation == "none"
                       or bool(getattr(result.plan, "array_reference_only", False)))
    if array_reference and any(layer.name in {"panel_outline", "panel_route", "panel_vcut",
                                               "panel_drill", "fiducial_copper", "fiducial_mask"}
                               for layer in layers):
        raise ValueError("仅图层阵列不可包含加工外形、分板刀路或新增装配标记，未导出")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    used = set()
    if array_reference:
        notes = ["仅图层阵列参考，不含分板刀路，不可用于生产。",
                 "panel_reference_envelope 是阵列尺寸参考，不是加工板外形。",
                 "unit_outline 为原板机械参考，未重新生成外形；panel_rails 如存在，仅表示工艺边参考范围。",
                 "原设计钻孔按阵列复制；不新增定位孔、邮票孔或 Mark。"]
    else:
        notes = ["ClearCAM · 拼板 CAM 复核清单（不是生产放行文件）",
                 "外框为 panel_outline；unit_outline 为原板轮廓与内槽参考，不能按整圈切断连接桥。",
                 "panel_rails 仅标示工艺边，不是铜层或钢网；panel_vcut 是 V 割线，panel_route 为带刀宽的槽示意。",
                 "panel_drill 为定位与邮票孔 NPTH；来源钻孔的镀层、孔径和原点须复核。Mark 仅在顶铜和阻焊开口。",
                 "请确认原始正负极性顺序、异形/内槽、层叠、连接强度、铜到刀路间距和厂商限制。"]
    if result.plan:
        p = result.plan
        l,b,r,t = p.panel
        notes += [f"成品 {r-l:.3f} × {t-b:.3f} mm · {result.params.cols} × {result.params.rows} 只"
                  f" · 步距 {p.pitch[0]:.3f} / {p.pitch[1]:.3f} mm",
                  f"桥 {len(p.tabs)} / 邮票孔 {len(p.bites)} / 定位孔 {len(p.tooling)} / Mark {len(p.fiducials)}",
                  *("注意："+warning for warning in p.warnings)]
    inner = sum(x.kind=="内层线路" for x in layers)
    has_two_sides = all(any(x.kind == kind for x in layers) for kind in ("顶层线路", "底层线路"))
    # A synthetic Mark layer alone is not a known stack; require original
    # layers on both sides. Refer to the copper span actually written below.
    has_original_top = any(x.kind == "顶层线路" and x.name != "fiducial_copper" for x in layers)
    generated_span = (1, inner+2) if has_two_sides and has_original_top else None
    inner_index = 1
    for i, layer in enumerate(layers, 1):
        if layer.negative:
            raise ValueError(f"{layer.name} 为负片，当前不能可靠导出")
        suffix = ".drl" if layer.kind == "钻孔" else ".gbr"
        stem = _export_basename(layer, i)
        name = stem + suffix
        k = 2
        while name.casefold() in used:
            name = f"{stem}_{k}{suffix}"
            k += 1
        used.add(name.casefold())
        written.append(directory/name)
        notes.append(f"{name}  |  {layer.kind}  |  {layer.name}  |  {layer.object_count} 图元")
    manifest = directory/"CAM_REVIEW.md"
    if any(path.exists() for path in written + [manifest]):
        raise FileExistsError("输出目录已有同名文件。请新建空文件夹，旧文件未覆盖。")
    with TemporaryDirectory(prefix="ClearCAM_", dir=directory) as stage:
        checked = []
        for layer, path in zip(layers, written):
            temp = Path(stage)/path.name
            if layer.kind == "钻孔":
                write_excellon(layer, temp, generated_span=generated_span)
                checked.append(verify_staged_layer(layer,temp,generated_span=generated_span))
                continue
            func = _file_function(layer.kind)
            if layer.kind == "内层线路":
                inner_index += 1
                physical = layer.copper_level if layer.copper_level is not None else inner_index
                func = f"Copper,L{physical},Inr"
            elif layer.kind == "底层线路":
                physical = layer.copper_level if layer.copper_level is not None else inner + 2
                func = f"Copper,L{physical},Bot"
            elif layer.kind == "板框" and layer.name != "panel_outline":
                func = "Other,UnitOutlineReference"
            elif layer.name == ARRAY_ENVELOPE_NAME:
                func = "Other,ArrayReferenceEnvelope"
            elif layer.name in {"panel_vcut","panel_route","panel_rails"}:
                func = "Other,"+layer.name
            write_gerber(layer,temp,func)
            checked.append(verify_staged_layer(layer,temp,function=func))
        notes.append(f"自动导出回读：{len(checked)}/{len(layers)} 文件通过图元、坐标、尺寸及声明属性核验；非生产放行。")
        # Keep per-file checksums for an operator who copies this export to
        # another CAM workstation. Hash the verified bytes, not source paths.
        checksums = {path.name: _file_sha256(Path(stage)/path.name)
                     for path in written}
        notes.append("导出文件 SHA-256（用于传输后复核）")
        notes.extend(f"{name}  {digest}" for name,digest in checksums.items())
        (Path(stage)/manifest.name).write_text("\n\n".join(notes)+"\n", encoding="utf-8-sig")
        import shutil
        import os
        created = []
        try:
            for path in written+[manifest]:
                # Never overwrite a pre-existing or concurrent file.
                with (Path(stage)/path.name).open("rb") as r, path.open("xb") as w:
                    stat = os.fstat(w.fileno())
                    created.append((path,stat.st_dev,stat.st_ino))
                    shutil.copyfileobj(r,w)
                if path.name in checksums and _file_sha256(path)!=checksums[path.name]:
                    raise OSError(f"{path.name} 发布后校验失败")
        except (OSError,ValueError):
            # Only remove our newly created output paths, not existing files
            # or paths replaced by another process.
            for path,dev,ino in reversed(created):
                try:
                    stat=path.stat()
                    if (stat.st_dev,stat.st_ino)==(dev,ino):
                        path.unlink()
                except FileNotFoundError:
                    pass
            raise
    return written
