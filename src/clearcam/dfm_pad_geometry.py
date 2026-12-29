"""Source-identified land geometry shared by mask and drilled-pad checks."""
from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, pi, sin

from shapely.errors import GEOSException

from .copper import _shape
from .dfm_legend_pad import _role, _trust
from .dfm_pasted_pad import _exact, exact_master_pads
from .model import Flash

_COMPONENT = {"COMPONENTPAD", "SMDPAD", "CONNECTORPAD", "BGAPAD", "CASTELLATEDPAD"}
ERRORS = (ValueError, ArithmeticError, TypeError, KeyError, IndexError, AttributeError, GEOSException)


@dataclass(frozen=True)
class Land:
    index: int
    obj: Flash
    role: str

    @property
    def xy(self):
        return self.obj.center.x, self.obj.center.y


def source_lands(snap, side):
    """Source roles can identify a pad, never its fitted part or ordinary status."""
    cu = snap.face(side, "线路")
    if not _trust(cu, side, "copper", "positive"):
        return []
    master = snap.board.reported_pad_masters.get(side)
    indices = {}
    if master is not None:
        try:
            indices = exact_master_pads(cu, master, side)
        except ERRORS:
            pass  # independent X2 declarations remain usable
    lands = []
    clears = any(o.polarity == "C" for o in cu.layer.flashes + cu.layer.draws + cu.layer.regions)
    for i, (surface, obj) in enumerate(cu.shapes):
        if not isinstance(obj, Flash):
            continue
        role = _role(obj)
        if role not in _COMPONENT:
            if role or i not in indices:
                continue
            role = "PAD_MASTER"
        # A clear exposure must not turn a source dimension into a claim
        # about a smaller surviving land. Reject cropped shapes.
        if clears and not surface.equals(_shape(obj).surface()):
            continue
        lands.append(Land(i, obj, role))
    return lands


def _vertices(feature):
    core = feature.core
    if core.geom_type == "Polygon":
        if core.interiors or not core.equals(core.convex_hull):
            raise ValueError("非凸图形不能用凸包替代")
        pts = list(core.exterior.coords)[:-1]
    elif core.geom_type == "Point" or core.geom_type == "LineString" and len(core.coords) == 2:
        pts = list(core.coords)
    else:
        raise ValueError("未知焊盘轮廓")
    if not 1 <= len(pts) <= 64:
        raise ValueError("焊盘顶点数超限")
    return pts


def expansion(pad, opening):
    """Continuous support differences of convex cores plus exact disk radii.

    For nested convex sets, min is the largest uniform dilation fitting
    inside the opening; max is the external Hausdorff distance. Also
    return the largest edge-normal offset, so square corners alone do not
    trigger an excessive side expansion. No discretized curve sampling.
    """
    # Exact coincident positive macros, including KiCad rounded rectangles
    # and custom polygons, need no convexity assumption or tessellation.
    a, b = pad.aperture, opening.aperture
    if (a.macro_geometry and a.macro_geometry == b.macro_geometry and a.rotation == b.rotation
            and pad.center == opening.center and not (a.hole or b.hole or a.macro_parameters or b.macro_parameters)):
        return 0., 0., 0.
    p, q = _exact(pad), _exact(opening)
    left, right = _vertices(p), _vertices(q)
    # Between adjacent edge normals the two support vertices are fixed.
    # The sinusoid (q-p).u has only two possible stationary directions.
    angles = set()
    for pts in (left, right):
        if len(pts) == 1:
            continue
        for (x, y), (u, v) in zip(pts, pts[1:] + pts[:1]):
            t = atan2(u-x, y-v)
            angles.update((t % (2*pi), (t+pi) % (2*pi)))
    dr = q.radius - p.radius
    if not angles:
        r = hypot(left[0][0]-right[0][0], left[0][1]-right[0][1])
        return dr-r, dr+r, dr+r

    def support(pts, t):
        x, y = cos(t), sin(t)
        return max(pts, key=lambda v: x*v[0]+y*v[1])

    def offset(t):
        x, y = support(left, t)
        u, v = support(right, t)
        return (u-x)*cos(t) + (v-y)*sin(t) + dr

    breaks = sorted(angles)
    values = [offset(t) for t in breaks]
    normal_max = max(values)
    for start, end in zip(breaks, breaks[1:] + [breaks[0]+2*pi]):
        mid = (start+end)/2
        x, y = support(left, mid)
        u, v = support(right, mid)
        t = atan2(v-y, u-x)
        for angle in (t, t+pi):
            if (angle-start) % (2*pi) < end-start:
                values.append(offset(angle))
    if not all(map(isfinite, values)):
        raise ValueError("无效开窗尺寸")
    return min(values), max(values), normal_max
