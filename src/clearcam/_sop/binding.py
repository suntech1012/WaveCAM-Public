import re, math
from math import radians, sin, cos
from .sop_gerber_anchors import require, number, point

def _only(values, reason):
    items = list(values)
    require(len(items) == 1, reason)
    return items[0]

def _step_units(raw):
    """Restricted to a single 3-D BRep context. An unused mm token cannot establish units."""
    text = re.sub(rb"/\*.*?\*/|'(?:[^']|'')*'", b"", raw, flags=re.S)
    text = re.sub(rb"\s+", b"", text)
    defs = re.findall(rb"(#\d+)=([^;]*);", text)
    entities = dict(defs)
    require(len(entities) == len(defs) and b"CONVERSION_BASED_UNIT" not in text,
            "conflicting STEP units")
    rep = _only((v for v in entities.values() if v.startswith(b"ADVANCED_BREP_SHAPE_REPRESENTATION(")),
                "ambiguous STEP representation")
    context_id, context = _only(((k, v) for k, v in defs if b"GLOBAL_UNIT_ASSIGNED_CONTEXT" in v),
                                "ambiguous STEP unit context")
    length_id, length = _only(((k, v) for k, v in defs if b"LENGTH_UNIT(" in v),
                              "ambiguous STEP length unit")
    units = re.search(rb"GLOBAL_UNIT_ASSIGNED_CONTEXT\(\((#\d+(?:,#\d+)*)\)\)", context)
    require(rep.endswith(b"," + context_id + b")") and b"GEOMETRIC_REPRESENTATION_CONTEXT(3)" in context
            and units and units[1].split(b",").count(length_id) == 1
            and length == b"(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))",
            "active STEP length unit must be mm")
    return dict(unit="mm", context=context_id.decode(), length_entity=length_id.decode())

def rigid_pose(side, angle, anchor, thickness):
    """STEP +Z points away from the board. Bottom is Rx(180) then Rz, never a 3-D reflection."""
    require(side in ("top", "bottom") and number(angle) and point(anchor)
            and number(thickness) and thickness > 0, "invalid side, angle, anchor or thickness")
    sign = 1 if side == "top" else -1
    z = sign * thickness / 2
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)
    matrix = [[c, -sign*s, 0, anchor[0]], [s, sign*c, 0, anchor[1]],
              [0, 0, sign, z], [0, 0, 0, 1]]
    return dict(side=side, angle_deg=angle, anchor_xy_mm=list(anchor),
                seat_board_z_mm=z, insertion_axis_board=[0, 0, -sign],
                board_outward_normal=[0, 0, sign], step_local_to_board=matrix,
                space="right-handed Gerber XY mm, z=0 at nominal board midplane",
                basis="numbered zero-offset STEP roots and unique two-face footprint alignment",
                cpl_side_convention_verified=False, cpl_angle_verified=False,
                cpl_origin_verified=False, actual_placement_verified=False)

def _transform(matrix, xyz):
    return [math.fsum(x*y for x, y in zip(row, [*xyz, 1])) for row in matrix[:3]]

def _pose(xy,angle,side,point):
    a=radians(angle);x,y=point; y=y if side=='top' else -y
    return (xy[0]+x*cos(a)-y*sin(a),xy[1]+x*sin(a)+y*cos(a))

def _flash_poly(f):
    from clearcam.render import aperture_path
    from PySide6.QtGui import QTransform
    from shapely.geometry import Polygon
    ap=f.aperture;shape=ap.shape.upper();require(f.polarity=='D' and ap.hole<=0 and (shape in ('C','R','RECT','O','OBROUND') or ap.macro_geometry),'unsupported actual aperture')
    transform=QTransform().translate(f.center.x,f.center.y)
    if ap.rotation:transform.rotate(ap.rotation)
    # Scale curves before flattening for sub-micron approximation, no circle-envelope fallback.
    path=QTransform().scale(1000,1000).map(transform.map(aperture_path(ap)));poly=Polygon([(p.x()/1000,p.y()/1000) for p in path.toFillPolygon()]);require(poly.is_valid and not poly.is_empty and poly.area>0,'invalid actual copper aperture')
    return poly
