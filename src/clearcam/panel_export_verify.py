"""Read every staged CAM file back before publishing a panel review package.

Numerical tolerance covers the 4.6 mm output writer's rounding (not a PCB
manufacturing tolerance). No claims about fabrication acceptance are made.
"""
from __future__ import annotations
from math import isfinite
from pathlib import Path

from .gerber import parse_gerber
from .excellon import parse_excellon
from .model import Aperture, Layer
from .macro_export import macro_record, polygon_record
from .parameter_macro import parameter_macro_record

TOL = 1.1e-6


def _near(a,b,tolerance=TOL):
    return isfinite(a) and isfinite(b) and abs(a-b)<=tolerance


def _point(a,b):
    return a is not None and b is not None and _near(a.x,b.x) and _near(a.y,b.y)


def _angle(a,b,period=360.0):
    return isfinite(a) and isfinite(b) and abs((a-b+period/2)%period-period/2)<=TOL


def _closed_vertices(pts):
    """The writer explicitly closes any open region contour."""
    if len(pts)>1 and _point(pts[0],pts[-1]):
        return pts[:-1]
    return pts


def _aperture(a: Aperture,b: Aperture):
    aliases={"RECT":"R","OBROUND":"O"}
    x=aliases.get(a.shape.upper(),a.shape.upper())
    y=aliases.get(b.shape.upper(),b.shape.upper())
    if x!=y or not _near(a.hole,b.hole):
        return False
    if x=="MACRO":
        original=parameter_macro_record(a)
        if original is not None:
            return (original==parameter_macro_record(b) and a.macro_parameters==b.macro_parameters
                    and a.macro_records==b.macro_records and a.macro_geometry==b.macro_geometry)
        # The local writer also supports fully evaluated positive composite and
        # simple outlines. Compare the complete canonical primitive record at
        # writer precision, not a derived diameter or a guessed bounding box.
        if polygon_record(a) is None:
            canonical = macro_record(a)
            return (canonical is not None and parameter_macro_record(b) is None
                    and canonical == macro_record(b))
        if len(b.macro_geometry)!=1:
            return False
        atom,other=a.macro_geometry[0],b.macro_geometry[0]
        if atom[0]!="P" or other[0]!="P" or len(atom[1])!=len(other[1]):
            return False
        return (_angle(atom[2],other[2]) and all(_near(x,u) and _near(y,v)
                for (x,y),(u,v) in zip(atom[1],other[1])))
    if not _near(a.size_x,b.size_x):
        return False
    if x in {"R","O"}:
        return _near(a.size_y_or_x,b.size_y_or_x) and _angle(a.rotation,b.rotation,180.)
    if x=="P":
        return a.polygon_vertices==b.polygon_vertices and _angle(a.rotation,b.rotation)
    return x=="C"


def verify_staged_layer(expected: Layer, path: Path, *, function: str|None=None,
                        generated_span: tuple[int,int]|None=None) -> dict:
    """Reparse serialized file and compare all primitives, geometry and metadata.

    Use expected physical layer role, not filename heuristics; the caller
    provides the exact emitted X2 role. Don't require original aperture IDs,
    which are intentionally remapped. Fail before publication on mismatch.
    """
    path=Path(path)
    def fail(detail):
        raise ValueError(f"导出回读校验失败：{path.name}：{detail}")
    is_drill=expected.kind=="钻孔"
    content=path.read_text(encoding="ascii")
    if not content.rstrip().endswith("M30" if is_drill else "M02*"):
        fail("文件结束标记缺失")
    try:
        parsed=(parse_excellon(path) if is_drill else parse_gerber(path))
    except (ValueError, OSError) as exc:
        fail(str(exc))
    if parsed.warnings:
        fail("；".join(parsed.warnings))
    if parsed.negative:
        fail("意外负片")
    actual_counts=tuple(len(seq) for seq in (parsed.draws,parsed.flashes,parsed.regions))
    expected_counts=tuple(len(seq) for seq in (expected.draws,expected.flashes,expected.regions))
    if actual_counts!=expected_counts:
        fail(f"图元数量 {actual_counts} != {expected_counts}")
    cache={}
    def ap(a,b):
        k=(a,b)
        if k not in cache: cache[k]=_aperture(a,b)
        return cache[k]
    for i,(a,b) in enumerate(zip(expected.draws,parsed.draws),1):
        if not (_point(a.start,b.start) and _point(a.end,b.end) and a.polarity==b.polarity and
                ap(a.aperture,b.aperture) and a.arc==b.arc):
            fail(f"第 {i} 条线/槽：坐标、光圈、极性或圆弧类型改变")
        if a.arc and (a.clockwise!=b.clockwise or not _point(a.center,b.center)):
            fail(f"第 {i} 条圆弧/弧槽：方向或圆心改变")
    for i,(a,b) in enumerate(zip(expected.flashes,parsed.flashes),1):
        if not (_point(a.center,b.center) and ap(a.aperture,b.aperture) and a.polarity==b.polarity):
            fail(f"第 {i} 个焊盘/钻孔：坐标、尺寸或极性改变")
    for i,(a,b) in enumerate(zip(expected.regions,parsed.regions),1):
        if a.polarity!=b.polarity or len(a.contours)!=len(b.contours):
            fail(f"第 {i} 个区域：轮廓数量或极性改变")
        for aa,bb in zip(a.contours,b.contours):
            aa,bb=_closed_vertices(aa),_closed_vertices(bb)
            if len(aa)!=len(bb) or not all(_point(x,y) for x,y in zip(aa,bb)):
                fail(f"第 {i} 个区域：顶点数量或坐标改变")
    if not is_drill:
        if function and tuple(x.lower() for x in function.split(","))!=parsed.file_function:
            fail(f"X2 文件功能改变：{parsed.file_function}")
        order=expected.verified_paint_order()
        if (order is not None and len({o.polarity for seq in (expected.draws,expected.flashes,expected.regions) for o in seq})>1
                and parsed.verified_paint_order()!=order):
            fail("原始光绘顺序改变")
    else:
        planned_plating=expected.drill_plated
        if expected.name=="panel_drill":
            planned_plating=False
        if planned_plating is not None and parsed.drill_plated!=planned_plating:
            fail("PTH/NPTH 镀层属性改变")
        span=generated_span if expected.name=="panel_drill" else expected.drill_span if expected.drill_depth=="through" else None
        if span and parsed.drill_span!=span:
            fail("钻孔物理层跨度改变")
    return {"name":path.name,"draws":actual_counts[0],"flashes":actual_counts[1],
            "regions":actual_counts[2],"file_function":parsed.file_function}
