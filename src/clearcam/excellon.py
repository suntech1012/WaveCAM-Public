"""Excellon drill and rout reader. Coordinates are returned in millimetres."""

from __future__ import annotations

from pathlib import Path
import re

from .file_function import apply_file_function
from .model import Aperture, Draw, Flash, Layer, Point


class ExcellonSyntaxError(ValueError):
    pass


def _decimal(raw: str) -> float:
    return float(raw.replace(":", "."))


def parse_excellon(path: str | Path) -> Layer:
    source = Path(path)
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    # Some CAD tools export Gerber-formatted drill files (D03 instead of T/tool hits).
    if "%FS" in text or "%ADD" in text or "M48" not in text.upper():
        from .gerber import parse_gerber
        layer = parse_gerber(source)
        if not layer.file_function:
            layer.kind = "钻孔"
        return layer
    return parse_excellon_text(text, source.name, source)


def _altium_inch_trailing_zeroes(lines: list[str]) -> bool:
    """Match the Altium dialect verified against its NC drill reports.

    This header's LZ retains leading zeroes (short fields omit trailing
    zeroes). Do not reinterpret LZ from exporters with other signatures.
    """
    units = set()
    saw_m48 = saw_width = saw_color = saw_tool = False
    for raw in lines:
        line = raw.strip().upper()
        if line in {"%", "M95"}:
            return units == {"INCH,LZ"} and saw_m48 and saw_width and saw_color and saw_tool
        saw_m48 |= line == "M48"
        if line.startswith(("INCH", "METRIC")):
            units.add(line)
        saw_width |= bool(re.fullmatch(r";FILE_FORMAT=\d+:\d+", line))
        saw_color |= line.startswith(";LAYER_COLOR=")
        saw_tool |= bool(re.fullmatch(r"T\d+F\d+S\d+C\d*\.\d+", line))
    return False


def _normalize_repeated_vertical_slots(lines):
    """Recognise missing trailing zeroes only in a uniform explicit inch batch."""
    from collections import Counter
    fmt = next((m for line in lines if (m:=re.fullmatch(
                r";FILE_FORMAT=([0-9]+):([0-9]+)",line.strip().upper()))),None)
    if not fmt or not any(line.strip().upper()=="INCH,LZ" for line in lines):
        return lines,0
    n=int(fmt[1])+int(fmt[2])
    def length(v):
        return len(v.lstrip("+-"))
    slots=[]
    for i,line in enumerate(lines[:-3]):
        a=re.fullmatch(r"G00X([-+]?[0-9]+)Y([-+]?[0-9]+)",line.strip().upper())
        if not a or length(a[1])!=n or lines[i+1].strip()!="M15" or lines[i+3].strip()!="M16":
            continue
        b=re.fullmatch(r"G01Y([-+]?[0-9]+)",lines[i+2].strip().upper())
        if b:
            slots.append((i,*a.groups(),b[1]))
    normal=[int(b)-int(a) for _,_,a,b in slots if length(a)==length(b)==n]
    if not 5<=n<=9 or len(normal)<max(8,.8*len(slots)):
        return lines,0
    delta,count=Counter(normal).most_common(1)[0]
    if count<.95*len(normal) or not .05<=abs(delta)*25.4/10**int(fmt[2])<=4.:
        return lines,0
    edits=[]
    for i,x,a,b in slots:
        da,db=n-length(a),n-length(b)
        if (da,db) not in ((1,0),(2,0),(0,1),(0,2)):
            continue
        aa,bb=a+"0"*da,b+"0"*db
        if int(bb)-int(aa)==delta and abs(int(b)-int(a))>=4*abs(delta):
            edits.append((i,x,aa,bb))
    if len(edits)<3:
        return lines,0
    out=list(lines)
    for i,x,a,b in edits:
        out[i],out[i+2]=f"G00X{x}Y{a}",f"G01Y{b}"
    return out,len(edits)


def parse_excellon_text(text: str, name: str = "Excellon", source: Path | None = None) -> Layer:
    layer = Layer(name=name, kind="钻孔", source=source)
    apply_file_function(layer, text)
    # Explicit vendor/our writer plating comments apply even when the
    # original physical hole span is not known. Never infer a span from it.
    plating = {v.upper() == "PLATED" for v in re.findall(
        r"(?im)^\s*;TYPE\s*=\s*(PLATED|NON_PLATED)\s*$",text)}
    if len(plating)>1 or (plating and layer.drill_plated is not None and layer.drill_plated not in plating):
        layer.warnings.append("钻孔 TYPE 镀层声明冲突，不能确认 PTH/NPTH")
        layer.drill_plated = None
    elif plating:
        layer.drill_plated = plating.pop()
    metric = True
    decimal_format = False
    leading_zeroes = True
    integer_digits, decimals = 3, 3
    tools: dict[int, Aperture] = {}
    current_tool: Aperture | None = None
    x = y = 0.0
    have_xy = False
    in_header = True
    mode = "drill"
    arc_cw: bool | None = None  # G02 clockwise / G03 counter-clockwise, modal
    route_start: Point | None = None
    lines = text.splitlines()
    altium_trailing = _altium_inch_trailing_zeroes(lines)
    repaired = 0
    if not altium_trailing:
        lines, repaired = _normalize_repeated_vertical_slots(lines)
    if repaired:
        layer.warnings.append(f"槽孔坐标尾零复核：{repaired} 条短坐标按同批槽长恢复，仅供预览")
    for line_number, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        upper = line.upper()
        if upper.startswith(";FILE_FORMAT="):
            # Altium comments out the coordinate format: ";FILE_FORMAT=2:5"
            # with bare integers such as X736295 == 7.36295 in.
            match = re.search(r"FILE_FORMAT=(\d+):(\d+)", upper)
            if match:
                integer_digits, decimals = int(match[1]), int(match[2])
            continue
        if not line or upper.startswith((";", "TA", "TF", "AT")):
            continue
        if upper == "M48":
            in_header = True
            continue
        if upper in {"M95", "%"}:
            in_header = False
            continue
        if upper.startswith("METRIC"):
            metric = True
            decimal_format = "TZ" in upper
            leading_zeroes = "LZ" in upper
            match = re.search(r"METRIC[^,]*,(\d)\.(\d)", upper)
            if match:
                integer_digits, decimals = int(match[1]), int(match[2])
            continue
        if upper.startswith("INCH"):
            metric = False
            decimal_format = "TZ" in upper
            leading_zeroes = "LZ" in upper
            match = re.search(r"INCH[^,]*,(\d)\.(\d)", upper)
            if match:
                integer_digits, decimals = int(match[1]), int(match[2])
            continue
        if upper.startswith(("FMAT", "VER", "ICI", "M71", "M72")):
            if upper == "M71":
                metric = True
            elif upper == "M72":
                metric = False
            continue
        tool_match = re.match(r"T(\d+)(.*)$", upper)
        if tool_match:
            number = int(tool_match[1])
            # Altium writes "T01F00S00C0.01181": feed/speed words sit between
            # the tool number and the C diameter, so the diameter is searched
            # anywhere in the remainder instead of right after the number.
            diameter_match = re.search(r"C([\d.:]+)", tool_match[2])
            if in_header or diameter_match is not None:
                if diameter_match is None:
                    layer.warnings.append(f"第 {line_number} 行刀具 T{number} 缺少直径")
                    continue
                diameter = _decimal(diameter_match[1]) * (1.0 if metric else 25.4)
                tools[number] = Aperture(number, "C", diameter)
            if number in tools:
                current_tool = tools[number]
            continue
        if "G85" in upper:
            start_raw, end_raw = upper.split("G85",1)
            def at(word, base):
                m=re.fullmatch(r"(?:X([-+]?\d*\.?\d+))?\s*(?:Y([-+]?\d*\.?\d+))?",word.strip())
                if m is None:
                    return None
                return Point(*(_parse_coord(raw,old,metric,decimal_format,leading_zeroes,
                                            integer_digits,decimals,
                                            trailing_zeros=altium_trailing and not metric)
                               for raw,old in zip(m.groups(),base)))
            start=at(start_raw,(x,y))
            end=at(end_raw,(start.x,start.y)) if start else None
            if (current_tool is None or not end_raw.strip() or not end or start==end
                    or (not have_xy and not all(c in start_raw for c in ("X","Y")))):
                layer.warnings.append(f"第 {line_number} 行 G85 槽孔缺少端点或刀具，未作为圆孔显示")
                continue
            layer.draws.append(Draw(start,end,current_tool))
            x,y=end.x,end.y
            have_xy = True
            mode,route_start,arc_cw="drill",None,None
            continue
        if upper in {"G00", "G0"} or upper.startswith(("G00X", "G00Y", "G0X", "G0Y")):
            mode = "route"
            arc_cw = None
            route_start = None
            if upper in {"G00", "G0"}:
                continue
        if upper == "G05":
            mode = "drill"
            continue
        if upper.startswith(("G01", "G1", "G02", "G2", "G03", "G3")):
            if upper.startswith(("G02", "G2")):
                arc_cw = True
            elif upper.startswith(("G03", "G3")):
                arc_cw = False
            else:
                arc_cw = None
            mode = "route"
            if "X" not in upper and "Y" not in upper and "I" not in upper and "J" not in upper:
                continue
        if upper in {"M15", "M16", "M17"}:
            mode = "route" if upper != "M16" else mode
            if upper == "M15":
                # Tool down at the last G00 location. Losing that point drops
                # the first routed segment of every conventional slot.
                route_start = Point(x, y)
                arc_cw = None
            else:
                route_start = None
            continue
        if upper in {"M30", "M00", "M25", "M31", "G40", "G90"}:
            continue
        match = re.match(
            r"(?:G0[01235]\s*)?(?:X([-+]?\d*\.?\d+))?\s*(?:Y([-+]?\d*\.?\d+))?"
            r"\s*(?:I([-+]?\d*\.?\d+))?\s*(?:J([-+]?\d*\.?\d+))?", upper)
        if match and any(group is not None for group in match.groups()):
            x = _parse_coord(match[1], x, metric, decimal_format, leading_zeroes, integer_digits, decimals,
                             trailing_zeros=altium_trailing and not metric)
            y = _parse_coord(match[2], y, metric, decimal_format, leading_zeroes, integer_digits, decimals,
                             trailing_zeros=altium_trailing and not metric)
            have_xy = True
            if current_tool is None:
                layer.warnings.append(f"第 {line_number} 行未选择刀具")
                continue
            if mode == "route":
                end = Point(x, y)
                if route_start is None:
                    route_start = end
                elif route_start != end:
                    if arc_cw is not None and (match[3] is not None or match[4] is not None):
                        # I/J are incremental offsets from the arc start to its centre.
                        i = _parse_coord(match[3], 0.0, metric, decimal_format, leading_zeroes, integer_digits, decimals,
                             trailing_zeros=altium_trailing and not metric)
                        j = _parse_coord(match[4], 0.0, metric, decimal_format, leading_zeroes, integer_digits, decimals,
                             trailing_zeros=altium_trailing and not metric)
                        center = Point(route_start.x + i, route_start.y + j)
                        layer.draws.append(Draw(route_start, end, current_tool,
                                                arc=True, clockwise=arc_cw, center=center))
                    else:
                        if arc_cw is not None:
                            layer.warnings.append(f"第 {line_number} 行圆弧锣程缺少 I/J 圆心偏移，按直线近似")
                        layer.draws.append(Draw(route_start, end, current_tool))
                    route_start = end
            else:
                layer.flashes.append(Flash(Point(x, y), current_tool))
            continue
        if re.match(r"T\d+", upper):
            current_tool = tools.get(int(re.match(r"T(\d+)", upper)[1]))
            continue
        layer.warnings.append(f"第 {line_number} 行暂不识别：{line[:60]}")
    from .native_drill import apply_native_drill
    apply_native_drill(layer,text)
    return layer


def _parse_coord(raw: str | None, old: float, metric: bool, decimal_format: bool,
                 leading_zeroes: bool, integer_digits: int, decimals: int, *,
                 trailing_zeros: bool = False) -> float:
    if raw is None:
        return old
    negative = raw.startswith("-")
    raw = raw.lstrip("+-")
    if "." in raw:
        value = float(raw)
    else:
        total = integer_digits + decimals
        if trailing_zeros:
            raw = raw.ljust(total, "0")
        elif leading_zeroes:
            raw = raw.zfill(total)
        else:
            raw = raw.rjust(total, "0")
        value = int(raw) / (10 ** decimals)
    if negative:
        value = -value
    return value * (1.0 if metric else 25.4)
