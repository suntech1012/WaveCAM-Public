"""Clean-room RS-274X (extended Gerber) reader used by ClearCAM."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from math import atan2, degrees, hypot, isfinite
import re

from .file_function import apply_file_function
from .model import Aperture, Board, Component, Draw, Flash, Layer, Point, Region


COMMAND_RE = re.compile(r"([A-Z])(-?\d+(?:\.\d+)?)")
LINEAR_RE = re.compile(r"(?:X(-?[0-9]+))?(?:Y(-?[0-9]+))?D0?([123])")
SELECT_RE = re.compile(r"G54D([0-9]{2,})")
APERTURE_RE = re.compile(r"%ADD(\d+)([A-Za-z_.$][^,*]*)(?:,([^*]*))?%")


class GerberSyntaxError(ValueError):
    pass


_HAS_CLEAR = re.compile(r"(?:%|\*)[ \t\r\n]*LP[ \t\r\n]*C[ \t\r\n]*\*", re.I)


class _ExposureList(list):
    __slots__ = ("_order", "_kind")

    def __init__(self, order: bytearray, kind: int) -> None:
        super().__init__()
        self._order = order
        self._kind = kind

    def append(self, obj) -> None:
        self._order.append(self._kind)
        super().append(obj)


class GerberParser:
    """Parse common RS-274X constructs without executing or loading source binaries."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.scale = 1.0
        self.integer_digits = 2
        self.decimal_digits = 4
        self.absolute = True
        self.leading_zeroes_omitted = True
        self.x = 0.0
        self.y = 0.0
        self.i = 0.0
        self.j = 0.0
        self.operation = 1
        self.interpolation = 1
        self.aperture: Aperture | None = None
        self.aperture_required = False
        self.pad_function = ""
        self.pin_ref = ""
        self.pin_number = ""
        self.component_ref = ""
        self.x3_attributes: dict[str, str] = {}
        self.net_names = ()
        self.apertures: dict[int, Aperture] = {}
        self.polarity = "D"
        self.single_quadrant = False
        self.in_region = False
        self.contour: list[Point] = []
        self.layer: Layer | None = None
        self.macros: dict[str, str] = {}
        self.sr: tuple[int, int, float, float] | None = None

    def parse(self, text: str, name: str = "Gerber", source: Path | None = None) -> Layer:
        self.reset()
        self.layer = Layer(name=name, kind=classify_layer(name), source=source)
        exposures = bytearray() if _HAS_CLEAR.search(text) else None
        if exposures is not None:
            self.layer.draws = _ExposureList(exposures, 0)
            self.layer.flashes = _ExposureList(exposures, 1)
            self.layer.regions = _ExposureList(exposures, 2)
        linear = LINEAR_RE.fullmatch
        select = SELECT_RE.fullmatch
        operation = self._operation_block
        layer = self.layer
        apply_file_function(layer, text)
        divisor = 10 ** self.decimal_digits
        prior_point = None
        for block in self._blocks(text):
            if block.startswith("%"):
                self._extended(block)
                divisor = 10 ** self.decimal_digits
                continue
            if block.startswith("G04"):
                # Standard comment attributes are data only. Recognize the
                # exact syntax and existing TA/TO/TD scope; never execute
                # geometry or arbitrary G04 text as an extended command.
                at=re.fullmatch(r"G04[ \t]*#@![ \t]*((?:TA\.AperFunction|TO\.(?:P|C|N|CFtp|CVal|CMnt|CRot)),[^*%\r\n]+|TO\.P|TD(?:\.(?:AperFunction|P|C|N|CFtp|CVal|CMnt|CRot))?)",block,re.I)
                if at:self._extended("%"+at[1]+"%")
                continue
            if (block[0] in "XY" and self.absolute and self.leading_zeroes_omitted
                    and self.interpolation == 1 and not self.in_region and self.sr is None and self.aperture is not None):
                m = linear(block)
                if m is not None:
                    rx, ry, mode = m.groups()
                    x0, y0 = self.x, self.y
                    x = x0 if rx is None else int(rx) / divisor * self.scale
                    y = y0 if ry is None else int(ry) / divisor * self.scale
                    self.x, self.y = x, y
                    if mode == "2":
                        self.operation = 2
                        prior_point = None
                    elif mode == "3":
                        self.operation = 3
                        prior_point = Point(x, y)
                        layer.flashes.append(self._flash(prior_point))
                    else:
                        self.operation = 1
                        if x0 != x or y0 != y:
                            start = prior_point if prior_point is not None else Point(x0, y0)
                            prior_point = Point(x, y)
                            layer.draws.append(Draw(start, prior_point, self.aperture,
                                                    polarity=self.polarity))
                        else:
                            if prior_point is None:
                                prior_point = Point(x, y)
                            if self.aperture.is_round:
                                layer.draws.append(Draw(prior_point, prior_point, self.aperture,
                                                        polarity=self.polarity))
                            else:
                                layer.flashes.append(self._flash(prior_point))
                    continue
            if block.startswith("G54D"):
                m = select(block)
                if m is not None:
                    code = int(m[1])
                    if code >= 10:
                        self.aperture = self.apertures.get(code)
                        self.aperture_required = True
                        if self.aperture is None:
                            layer.warnings.append(f"引用了未定义的光圈 D{code}")
                        continue
            operation(block)
            prior_point = None
        if self.in_region:
            self.layer.warnings.append("文件结尾仍有未闭合的区域（G36/G37）")
        if exposures is not None:
            # Remove the recorder before handing mutable geometry to consumers.
            self.layer.native_paint_order = bytes(exposures)
            self.layer.draws = list(self.layer.draws)
            self.layer.flashes = list(self.layer.flashes)
            self.layer.regions = list(self.layer.regions)
        return self.layer

    def _blocks(self, text: str):
        # Percent delimiters enclose extended blocks. Keep an AM body
        # together; its own asterisks delimit primitive records.
        for i, section in enumerate(text.lstrip("\\ufeff").replace("\\r","").split("%")):
            if i % 2 and section.lstrip().startswith("AM"):
                yield "%" + section.strip() + "%"
                continue
            for command in section.split("*"):
                command = command.strip()
                if command:
                    yield "%" + command + "%" if i % 2 else command

    def _extended(self, block: str) -> None:
        body = block.strip("%").replace("\n", "")
        upper = body.upper()
        if upper.startswith("FS"):
            match = re.search(r"([LA])([AI])X(\d)(\d)Y(\d)(\d)", upper)
            if not match:
                raise GerberSyntaxError(f"无法识别坐标格式：{body}")
            self.leading_zeroes_omitted = match[1] == "L"
            self.absolute = match[2] == "A"
            self.integer_digits, self.decimal_digits = int(match[3]), int(match[4])
        elif upper == "MOMM":
            self.scale = 1.0
        elif upper == "MOIN":
            self.scale = 25.4
        elif upper.startswith("AM"):
            end = upper.find("%")
            content = body[2:] if end < 0 else body[2:end]
            name = content.split("*", 1)[0]
            self.macros[name.upper()] = content
        elif upper.startswith("TA.APERFUNCTION,"):
            self.pad_function = upper.split(",")[1].strip()
        elif upper=="TO.P" or upper.startswith("TO.P,"):
            fields=body.split(",")
            self.pin_ref=self.pin_number=""
            if len(fields) in (3,4) and all(self._valid_attribute(v) for v in fields[1:3]):
                self.pin_ref,self.pin_number=fields[1:3]
            elif upper=="TO.P":
                self.layer.warnings.append("X2 invalid pin identity")
        elif upper.startswith("TO.C,"):
            fields=body.split(",")
            ref=fields[1] if len(fields)==2 and self._valid_attribute(fields[1]) else "?"
            if ref!=self.component_ref:
                # A newly encountered identity cannot inherit an earlier part's
                # physical metadata if the exporter omits it.
                self.x3_attributes.clear()
            self.component_ref=ref
        elif upper.startswith(("TO.CFTP,", "TO.CVAL,", "TO.CMNT,", "TO.CROT,")):
            key,_,value=body.partition(",")
            key=key.upper()[3:]
            if self.layer.file_function[:1]==("component",):
                decoded=self._x3_text(value)
                if decoded is not None:self.x3_attributes[key]=decoded
                else:self.x3_attributes.pop(key,None)
        elif upper.startswith("TO.N,"):
            fields=body.split(",")[1:]
            self.net_names=tuple(fields) if fields and len(fields)<=64 and all(self._valid_attribute(v) for v in fields) else ()
        elif upper=="TD":
            self.pad_function=self.pin_ref=self.pin_number=self.component_ref=""
            self.x3_attributes.clear()
            self.net_names=()
        elif upper=="TD.APERFUNCTION":
            self.pad_function=""
        elif upper=="TD.P":
            self.pin_ref=self.pin_number=""
        elif upper=="TD.C":
            self.component_ref=""
            self.x3_attributes.clear()
        elif upper in {"TD.CFTP","TD.CVAL","TD.CMNT","TD.CROT"}:
            self.x3_attributes.pop(upper[3:],None)
        elif upper=="TD.N":
            self.net_names=()
        elif upper.startswith("AD"):
            match = APERTURE_RE.match(block)
            if not match:
                raise GerberSyntaxError(f"无法识别光圈：{body}")
            code = int(match[1])
            shape = match[2]
            # Aperture sizes follow the MO unit: %ADD10C,0.001* under MOIN means
            # 0.001 inch = 0.0254 mm. Convert immediately so every consumer works
            # in millimetres only.
            raw_parameters = tuple(float(v) for v in (match[3] or "").split("X") if v)
            parameters = tuple(v * self.scale for v in raw_parameters)
            self.apertures[code] = self._make_aperture(code, shape, parameters, raw_parameters)
            if self.pad_function:
                self.apertures[code] = replace(self.apertures[code], pad_function=self.pad_function)
            if self.aperture is None:
                self.aperture = self.apertures[code]
        elif upper.startswith("LP"):
            polarity = body[2:3].upper()
            if polarity not in {"D", "C"}:
                self.layer.warnings.append(f"未知层极性 {body}")
            else:
                self.polarity = polarity
        elif upper == "IPNEG":
            # Global image inversion is not a local LPC exposure. Do not let
            # the positive-review exporter silently remove global inversion.
            self.layer.negative = True
        elif upper == "ASAXBY" or upper.startswith("AS"):
            # Axis selection is uncommon in PCB Gerber; retain explicit limitation.
            self.layer.warnings.append("轴选择 AS 命令暂未实现，按默认 X/Y 轴处理")
        elif upper.startswith("SR"):
            numbers = COMMAND_RE.findall(body)
            values = {key: float(value) for key, value in numbers}
            if not values or (values.get("X", 1) == 1 and values.get("Y", 1) == 1):
                self.sr = None
            else:
                self.layer.warnings.append("含 Gerber 步进重复 SR：自定义光圈输出需复核")
                self.sr = (int(values.get("X", 1)), int(values.get("Y", 1)),
                           values.get("I", 0), values.get("J", 0))
        elif upper in {"LPD", "LPC", "IPPOS", "IPNEG"}:
            return
        elif upper.startswith(("OF", "MI", "SF")):
            self.layer.warnings.append(f"未解析图像变换：{body[:80]}")
        elif upper.startswith(("TF", "TA", "TO", "TD", "LN", "IN")):
            return
        else:
            self.layer.warnings.append(f"暂不支持的扩展命令：{body[:80]}")

    def _make_aperture(self, code: int, shape: str, parameters: tuple[float, ...],raw_parameters=()) -> Aperture:
        upper = shape.upper()
        if upper not in {"C","R","O","P"}:
            from .gerber_macro import positive_macro, preview_macro
            # Preserve the existing exact rotated rectangle specialization.
            if not raw_parameters:
                rect=self._constant_macro_rectangle(code,upper)
                if rect is not None:return rect
            from .parameter_macro import certify_parameter_macro
            certified=certify_parameter_macro(self.macros.get(upper,""),parameters,self.scale)
            if certified:
                records,geometry,radius=certified
                return Aperture(code,"MACRO",2*radius,macro_name=shape,macro_parameters=parameters,
                                macro_geometry=geometry,keepout_radius=radius,macro_records=records)
            explicit=positive_macro(code,upper,self.macros.get(upper,""),raw_parameters,self.scale)
            if explicit is not None:return explicit
            preview=preview_macro(code,shape,self.macros.get(upper,""),raw_parameters,self.scale)
            if preview is not None:
                self.layer.warnings.append(f"D{code} 宏光圈 {shape} 按原定义显示，仅供预览，不作为生产几何证据")
                return preview
        if upper not in {"C","R","O","P"} and not parameters:
            rect = self._constant_macro_rectangle(code, upper)
            if rect is not None:
                return rect
            explicit = self._constant_positive_macro(code, upper)
            if explicit is not None:
                return explicit
            self.layer.warnings.append(f"D{code} 自定义光圈 {shape} 暂未完整解析，按占位预览")
            return Aperture(code,"MACRO",.01,macro_name=shape)
        if not parameters:
            raise GerberSyntaxError(f"D{code} 光圈没有尺寸")
        if upper == "C":
            return Aperture(code, "C", parameters[0], hole=parameters[1] if len(parameters) > 1 else 0)
        if upper in {"R", "O"}:
            return Aperture(code, upper, parameters[0], parameters[1] if len(parameters) > 1 else parameters[0],
                            hole=parameters[2] if len(parameters) > 2 else 0)
        if upper == "P":
            # Vertex count and degrees are dimensionless, even in MOIN files.
            raw = raw_parameters or parameters
            return Aperture(code, upper, parameters[0], polygon_vertices=int(raw[1]) if len(raw) > 1 else 3,
                            rotation=raw[2] if len(raw) > 2 else 0,
                            hole=parameters[3] if len(parameters) > 3 else 0)
        from .panel_keepout import macro_radius
        from .parameter_macro import certify_parameter_macro
        definition=self.macros.get(upper,"")
        certified=certify_parameter_macro(definition,parameters,self.scale)
        if certified:
            records,geometry,radius=certified
            return Aperture(code,"MACRO",2*radius,macro_name=shape,macro_parameters=parameters,
                            macro_geometry=geometry,keepout_radius=radius,macro_records=records)
        self.layer.warnings.append(f"D{code} 参数宏光圈 {shape} 未完整解析，按占位预览")
        return Aperture(code, "MACRO", parameters[0] if parameters else 0.01,
                        macro_name=shape, macro_parameters=parameters,
                        keepout_radius=macro_radius(definition, parameters, self.scale))

    def _constant_positive_macro(self, code, name):
        """Exact union of constant positive outline, centre-line and circle primitives."""
        records = [r.strip() for r in self.macros.get(name,"").split("*")[1:]
                   if r.strip() and not r.strip().startswith(("0 ","0,"))]
        atoms, radius = [],0.
        if not 1<=len(records)<=24:
            return None
        try:
            for record in records:
                kind,polarity,*v=map(float,record.split(","))
                if polarity!=1 or not all(isfinite(a) for a in v):
                    return None
                if kind==1 and len(v) in (3,4) and v[0]>0:
                    diam,x,y=(a*self.scale for a in v[:3])
                    rot=v[3] if len(v)==4 else 0.
                    atoms.append(("C",diam,x,y,rot))
                    radius=max(radius,hypot(x,y)+diam/2)
                elif kind==21 and len(v)==5 and min(v[:2])>0:
                    w,h,x,y=(a*self.scale for a in v[:4])
                    atoms.append(("R",w,h,x,y,v[4]))
                    radius=max(radius,hypot(x,y)+hypot(w,h)/2)
                elif kind==4 and v[0].is_integer() and 3<=v[0]<=64 and len(v)==2*int(v[0])+4:
                    points=tuple((v[i]*self.scale,v[i+1]*self.scale)
                                 for i in range(1,len(v)-1,2))
                    if points[0]!=points[-1]:
                        return None
                    atoms.append(("P",points,v[-1]))
                    radius=max(radius,max(hypot(*p) for p in points))
                else:
                    return None
        except (ValueError, IndexError):
            return None
        return Aperture(code,"MACRO",2*radius,macro_name=name,macro_geometry=tuple(atoms))

    def _constant_macro_rectangle(self, code, name):
        """Altium rotated pads: exact centred four-corner outline, not a disc."""
        records = [r.strip() for r in self.macros.get(name,"").split("*")[1:]
                   if r.strip() and not r.strip().startswith(("0 ","0,"))]
        if len(records) != 1:
            return None
        fields=records[0].split(",")
        if len(fields)!=14 or fields[:3]!=["4","1","4"]:
            return None
        try:
            values=[float(raw) for raw in fields[3:]]
        except ValueError:
            return None
        if not all(isfinite(x) for x in values):
            return None
        xy=[(values[i]*self.scale,values[i+1]*self.scale) for i in range(0,10,2)]
        if hypot(xy[4][0]-xy[0][0],xy[4][1]-xy[0][1])>.002:
            return None
        a,b,c,d=xy[:4]
        edges=[(q[0]-p[0],q[1]-p[1]) for p,q in zip((a,b,c,d),(b,c,d,a))]
        u,v,w,z=edges
        width,height=hypot(*u),hypot(*v)
        if (min(width,height)<.001 or
                abs(u[0]*v[0]+u[1]*v[1])>width*height*.003 or
                hypot(u[0]+w[0],u[1]+w[1])>.002 or
                hypot(v[0]+z[0],v[1]+z[1])>.002 or
                hypot(sum(t[0] for t in xy[:4]),sum(t[1] for t in xy[:4]))>.004):
            return None
        return Aperture(code,"R",width,height,rotation=(degrees(atan2(u[1],u[0]))+values[-1])%180)

    def _operation_block(self, block: str) -> None:
        assert self.layer is not None
        body = block.replace("\n", "")
        upper = body.upper()
        if upper.startswith("G04") or upper.startswith("G4"):
            return
        commands = COMMAND_RE.findall(body)
        if not commands:
            return
        raw = {key: value for key, value in commands}
        # G54/G74/G75 are modal, not coordinate commands.
        if re.search(r"(?:^|D\d+)G(?:54|74|75)", upper) or upper.startswith(("G54", "G74", "G75")):
            if "G74" in upper:
                self.single_quadrant = True
            elif "G75" in upper:
                self.single_quadrant = False
        g_codes = [int(value) for key, value in commands if key == "G"]
        self.interpolation = next((g for g in reversed(g_codes) if g in (1,2,3)),
                                  self.interpolation)
        if 70 in g_codes:
            self.scale = 25.4
        if 71 in g_codes:
            self.scale = 1.0
        if 90 in g_codes:
            self.absolute = True
        if 91 in g_codes:
            self.absolute = False
        if 74 in g_codes:
            self.single_quadrant = True
        if 75 in g_codes:
            self.single_quadrant = False
        if 36 in g_codes:
            self.in_region = True
            self.contour = []
            return
        if 37 in g_codes:
            self._finish_region()
            return
        operation_set = False
        if "D" in raw:
            d_code = int(raw["D"])
            if d_code >= 10:
                self.aperture = self.apertures.get(d_code)
                self.aperture_required = True
                if self.aperture is None:
                    self.layer.warnings.append(f"引用了未定义的光圈 D{d_code}")
                return
            if d_code in {1, 2, 3}:
                self.operation = d_code
                operation_set = True
        if not any(k in raw for k in ("X","Y","I","J")):
            # D01/D02/D03 may stand alone; the operation then applies at the
            # current point. Altium exports ordinary pads as ``X..Y..D02*``
            # followed by a bare ``D03*``, so dropping these loses every flash.
            if operation_set and not self.in_region and self.operation == 3:
                if self.aperture is None:
                    self.layer.warnings.append(f"未选择光圈，跳过：{body[:60]}")
                else:
                    self._add_flash(self._flash(Point(self.x, self.y)))
            elif operation_set and not self.in_region and self.operation == 1 and self.aperture is not None \
                    and not self.aperture.is_round:
                # bare D01 at the current point: prints the aperture itself when
                # the pen is rectangular / polygonal (nothing with a round pen)
                self._add_flash(self._flash(Point(self.x, self.y)))
            return
        if self.aperture is None:
            # Aperture is mandatory for D01/D03, but not for moving to a region's start.
            if not self.in_region and self.operation in {1, 3}:
                self.layer.warnings.append(f"未选择光圈，跳过：{body[:60]}")
                return
        x = self._coordinate(raw.get("X"), self.x)
        y = self._coordinate(raw.get("Y"), self.y)
        start = Point(self.x, self.y)
        end = Point(x, y)
        i = self._coordinate(raw.get("I"), 0.0, always_delta=True)
        j = self._coordinate(raw.get("J"), 0.0, always_delta=True)
        arc = self.interpolation in (2,3) or "I" in raw or "J" in raw
        clockwise = self.interpolation == 2
        full_circle = arc and not self.single_quadrant and (i != 0. or j != 0.)
        if self.in_region:
            # The preview stores one polyline and drops interpolation metadata.
            # Do not let a lossy contour become authoritative DFM geometry.
            if self.contour and (self.operation != 1 or arc):
                message = "区域含多轮廓或非直线操作，预览轮廓不可用于精确测量"
                if message not in self.layer.warnings:
                    self.layer.warnings.append(message)
            if self.contour:
                self.contour.extend(self._arc_points(start, end, i, j, arc, clockwise)[1:] if arc else [end])
            else:
                self.contour.append(end)
        elif self.operation == 3:
            self._add_flash(self._flash(end))
        elif self.operation in {1, 2}:
            if self.operation == 1 and (start != end or full_circle):
                self._add_draw(Draw(start, end, self.aperture, arc, clockwise,
                                    Point(self.x + i, self.y + j) if arc else None, self.polarity))
            elif self.operation == 1 and start == end:
                if self.aperture.is_round:
                    self._add_draw(Draw(start, end, self.aperture, polarity=self.polarity))
                else:
                    # Retain historical compatibility for non-standard Altium
                    # rectangular-pad draws; do not recategorize circular draws.
                    self._add_flash(self._flash(end))
        self.x, self.y = x, y

    def _arc_points(self, start: Point, end: Point, i: float, j: float,
                    arc: bool, clockwise: bool) -> list[Point]:
        if not arc:
            return [start, end]
        from .model import arc_points
        return arc_points(start, end, Point(start.x + i, start.y + j), clockwise, self.single_quadrant)

    def _coordinate(self, raw: str | None, old: float, always_delta: bool = False) -> float:
        """Decode one coordinate word using the active FS zero-suppression mode."""
        if raw is None:
            return 0.0 if always_delta else old
        negative = raw.startswith("-")
        digits = raw.lstrip("+-")
        if "." in digits:
            value = float(digits)
        elif self.leading_zeroes_omitted:
            # Leading zeros suppressed: digits are right aligned, the final
            # `decimal_digits` characters form the fraction.
            value = int(digits) / (10 ** self.decimal_digits)
        else:
            # Trailing zeros suppressed: digits are left aligned, the integer
            # part keeps its full width and the fraction is right-padded.
            int_part = digits[:self.integer_digits]
            frac_part = digits[self.integer_digits:]
            value = int(int_part) if int_part else 0
            if frac_part:
                value += int(frac_part.ljust(self.decimal_digits, "0")) / (10 ** self.decimal_digits)
        if negative:
            value = -value
        value *= self.scale
        if always_delta or self.absolute:
            return value
        return old + value

    def _add_draw(self, draw: Draw) -> None:
        assert self.layer is not None
        if self.sr is None:
            self.layer.draws.append(draw)
            return
        nx, ny, dx, dy = self.sr
        for ix in range(nx):
            for iy in range(ny):
                ox, oy = ix * dx, iy * dy
                shift = lambda p: Point(p.x + ox, p.y + oy)
                self.layer.draws.append(replace(draw, start=shift(draw.start), end=shift(draw.end),
                                                center=shift(draw.center) if draw.center else None))

    @staticmethod
    def _valid_attribute(value):
        # Keep simple exact attribute values. Unsupported escaped or malformed
        # field content must not create a guessed pin identity.
        return bool(value and len(value)<=256 and value==value.strip()
                    and value.isprintable() and "\\" not in value)

    @staticmethod
    def _x3_text(value):
        # Decode only defined Unicode escapes in textual metadata; commas in
        # actual parameter values arrive escaped. Invalid text stays unknown.
        if len(value)>1024 or "," in value:return None
        try:
            value=re.sub(r"\\u([0-9a-fA-F]{4})",lambda m:chr(int(m[1],16)),value)
        except (ValueError,OverflowError):
            return None
        return value if len(value)<=256 and value.isprintable() and "\\" not in value else None

    def _capture_x3_component(self,point):
        role=self.layer.file_function
        if (len(role)!=3 or role[0]!="component" or role[2] not in {"top","bot"}
                or not re.fullmatch(r"l[1-9][0-9]{0,3}",role[1])
                or self.aperture.pad_function!="COMPONENTMAIN"
                or self.operation!=3 or self.polarity!="D" or self.sr is not None
                or not self.absolute or self.layer.file_polarity in {"negative","unknown"}
                or self.component_ref in {"","?"} or not all(isfinite(x) for x in (point.x,point.y))):
            return
        attr=self.x3_attributes
        try:
            angle=float(attr.get("CROT",""))
            known=isfinite(angle)
        except ValueError:
            angle,known=0.,False
        if not known:angle=0.
        # Rotation is retained as declared, never a verified body orientation.
        # Unknown rotation remains marked; zero is only a display placeholder.
        self.layer.x3_components.append(Component(
            refdes=self.component_ref,x=point.x,y=point.y,rotation=angle%360,
            side="top" if role[2]=="top" else "bottom",comment=attr.get("CVAL",""),
            placement_source="gerber-x3:"+self.layer.name,rotation_known=known,
            footprint=attr.get("CFTP",""),mount_type=attr.get("CMNT","")))

    def _flash(self, point):
        if self.layer.file_function[:1]==("component",):
            self._capture_x3_component(point)
        ref=self.pin_ref
        pin=self.pin_number
        if self.component_ref and self.component_ref!=ref:
            ref=pin=""
        if self.sr is not None or self.polarity!="D":
            ref=pin=""
        return Flash(point,self.aperture,self.polarity,ref,pin,
                     self.net_names if self.polarity=="D" and self.sr is None else ())

    def _add_flash(self, flash: Flash) -> None:
        assert self.layer is not None
        if self.sr is None:
            self.layer.flashes.append(flash)
            return
        nx, ny, dx, dy = self.sr
        for ix in range(nx):
            for iy in range(ny):
                self.layer.flashes.append(replace(flash, center=Point(flash.center.x + ix * dx, flash.center.y + iy * dy)))

    def _finish_region(self) -> None:
        assert self.layer is not None
        self.in_region = False
        if len(self.contour) < 3:
            self.layer.warnings.append("区域缺少有效轮廓")
        if len(self.contour) >= 3:
            if self.sr is None:
                self.layer.regions.append(Region((tuple(self.contour),), self.polarity))
            else:
                nx, ny, dx, dy = self.sr
                for ix in range(nx):
                    for iy in range(ny):
                        contour = tuple(Point(p.x + ix * dx, p.y + iy * dy) for p in self.contour)
                        self.layer.regions.append(Region((contour,), self.polarity))
        self.contour = []


def classify_layer(name: str) -> str:
    """Classify common CAD file names and Gerber .TF/.LN labels."""
    lower = name.lower()
    stem = Path(lower).stem
    suffix = Path(lower).suffix
    if suffix in {".gd1",".gg1"} or re.search(r"drill[_ -]?(?:map|guide|drawing)", lower):
        return "其他"  # plotted symbols are not physical drilled holes
    if suffix in {".drl", ".xln", ".exc", ".drill"} or "drill" in lower:
        return "钻孔"
    if suffix in {".gko", ".gm1", ".gml", ".outline"} or "profile" in lower or "outline" in lower:
        return "板框"
    mapping = {
        ".gtl": "顶层线路", ".gbl": "底层线路", ".g1": "内层线路", ".g2": "内层线路",
        ".g3": "内层线路", ".g4": "内层线路", ".gts": "顶层阻焊", ".gbs": "底层阻焊",
        ".gto": "顶层丝印", ".gbo": "底层丝印", ".gtp": "顶层钢网", ".gbp": "底层钢网",
    }
    if suffix in mapping:
        return mapping[suffix]
    if "copper" in lower or "signal" in lower:
        if any(word in lower for word in ("bot", "bottom", "_b")):
            return "底层线路"
        # Altium names inner copper "Copper_Signal_1/2/..." in panel exports;
        # the trailing number is the inner layer index, not a top layer.
        if "inner" in lower or re.search(
                r"(?:copper[_-]?signal|copper|signal|mid[_-]?layer|layer)[_-]?(\d+)$", stem):
            return "内层线路"
        return "顶层线路"
    if any(word in lower for word in ("solder", "mask")):
        return "底层阻焊" if any(word in lower for word in ("bot", "bottom")) else "顶层阻焊"
    if any(word in lower for word in ("legend", "silk")):
        return "底层丝印" if any(word in lower for word in ("bot", "bottom")) else "顶层丝印"
    if "paste" in lower:
        return "底层钢网" if any(word in lower for word in ("bot", "bottom")) else "顶层钢网"
    if "pads" in lower:
        return "底层焊盘" if any(word in lower for word in ("bot", "bottom")) else "顶层焊盘"
    return "其他"


def parse_gerber(path: str | Path) -> Layer:
    source = Path(path)
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    parser=GerberParser()
    layer=parser.parse(text,source.name,source)
    # A genuinely empty positive paste or legend film is not an unreadable
    # copper/drill layer. Require a closed, strict header-only file with
    # explicit source layer identity; never infer absence from a filename.
    if (not layer.object_count and not layer.warnings and not layer.negative
            and len(layer.file_function)==2
            and layer.file_function[0] in ("paste","legend")
            and layer.file_function[1] in ("top","bot","bottom")
            and layer.file_polarity=="positive"):
        blocks=list(parser._blocks(text))
        fs=mo=end=0; safe=bool(blocks and blocks[-1]=="M02")
        for b in blocks:
            if b.startswith("G04"):
                if "#@!" in b and not re.fullmatch(r"G04[ \t]*#@![ \t]*TF\.(?:SameCoordinates|[A-Za-z0-9]+,[^*%\r\n]+)",b):safe=False
                continue
            if re.fullmatch(r"%TF\.[A-Za-z0-9]+,[^*%\r\n]+%",b):continue
            if re.fullmatch(r"%FSLAX[1-6][1-7]Y[1-6][1-7]%",b):fs+=1
            elif b in ("%MOMM%","%MOIN%"):mo+=1
            elif b=="M02":end+=1
            elif b not in ("G01","G75","%LPD%"):safe=False
        declared=bool(safe and fs==mo==end==1)
        layer.explicit_empty_paste=declared and layer.file_function[0]=="paste"
        layer.explicit_empty_legend=declared and layer.file_function[0]=="legend"
    return layer
