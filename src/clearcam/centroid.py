"""Centroid / Pick&Place file import for component search.

Gerber carries no reference designators; reliable component lookup uses the
CAD-exported centroid file (designator + XY + rotation). This parses the common
CSV variants (Altium Pick&Place, generic CSV) with column and unit auto-detection.
All coordinates are returned in millimetres.
"""

from __future__ import annotations

import csv
import math
import io
import re
from pathlib import Path

from .model import Component

_DESIGNATOR_KEYS = ("designator", "refdes", "ref des", "reference", "ref", "位号", "元件位号", "name")
_X_KEYS = ("center-x", "center x", "midx", "mid x", "locationx", "location x", "posx", "pos x", "x")
_Y_KEYS = ("center-y", "center y", "midy", "mid y", "locationy", "location y", "posy", "pos y", "y")
_ROT_KEYS = ("rotation", "rotate", "angle", "rot", "旋转")
_SIDE_KEYS = ("layer", "side", "boardside", "board side", "层", "面")
_COMMENT_KEYS = ("comment", "value", "description", "备注", "值")


def _norm(s: str) -> str:
    return re.sub(r"[\s_()（）\[\]]+", "", s.strip().lower())


def _find_column(headers: list[str], keys) -> int | None:
    normed = [_norm(h) for h in headers]
    # exact-ish match first
    for key in keys:
        k = _norm(key)
        for i, h in enumerate(normed):
            if h == k:
                return i
    # substring match (e.g. "center-x(mm)" contains "center-x")
    for key in keys:
        k = _norm(key)
        for i, h in enumerate(normed):
            if k and k in h:
                return i
    return None


def _unit_factor(header: str, values: list[float]) -> float:
    h = header.lower()
    if "mil" in h:
        return 0.0254
    if "mm" in h or "毫米" in h:
        return 1.0
    if "inch" in h or "(in)" in h or "英寸" in h:
        return 25.4
    # no unit hint: large magnitudes imply mils
    if values and max(abs(v) for v in values) > 1000:
        return 0.0254
    return 1.0


def _to_float(s: str) -> float | None:
    s = s.strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_centroid_text(text: str, name: str = "centroid") -> list[Component]:
    # strip comment lines starting with # or //
    lines = [ln for ln in text.replace("\r", "").split("\n")
             if ln.strip() and not ln.strip().startswith(("#", "//"))]
    if not lines:
        return []
    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []

    # locate header row: the first row containing a designator-like column
    header_idx = 0
    for i, r in enumerate(rows[:5]):
        if _find_column(r, _DESIGNATOR_KEYS) is not None:
            header_idx = i
            break
    headers = rows[header_idx]
    di = _find_column(headers, _DESIGNATOR_KEYS)
    xi = _find_column(headers, _X_KEYS)
    yi = _find_column(headers, _Y_KEYS)
    ri = _find_column(headers, _ROT_KEYS)
    si = _find_column(headers, _SIDE_KEYS)
    ci = _find_column(headers, _COMMENT_KEYS)
    if di is None or xi is None or yi is None:
        raise ValueError("无法识别坐标文件列（需含位号/Designator 与 X、Y 坐标列）")

    data = rows[header_idx + 1:]
    xs = [v for r in data if (v := _to_float(r[xi] if xi < len(r) else "")) is not None]
    ys = [v for r in data if (v := _to_float(r[yi] if yi < len(r) else "")) is not None]
    fx = _unit_factor(headers[xi], xs)
    fy = _unit_factor(headers[yi], ys)

    # Opt-in body contract: explicit centres in mm and angle in board top view,
    # including bottom parts. Ordinary PnP rotations are ambiguous.
    fields = [_norm(h) for h in headers]
    required = ("centerxmm","centerymm","mounttype","bodywidthmm","bodyheightmm","boardccwdeg","side")
    verified = all(fields.count(k)==1 for k in required)
    if verified:
        bx, by, mount, width, height, angle, face = map(fields.index, required)
        verified = (xi, yi, si) == (bx, by, face)
    components = []
    for r in data:
        if di >= len(r):
            continue
        ref = r[di].strip().strip('"')
        if not ref:
            continue
        x = _to_float(r[xi] if xi < len(r) else "")
        y = _to_float(r[yi] if yi < len(r) else "")
        if x is None or y is None:
            continue
        rot = _to_float(r[ri] if ri is not None and ri < len(r) else "") or 0.0
        side_raw = (r[si].strip().lower() if si is not None and si < len(r) else "")
        side = "bottom" if any(k in side_raw for k in ("bot", "bottom", "b", "底")) else "top"
        comment = r[ci].strip() if ci is not None and ci < len(r) else ""
        body = None
        if verified and side_raw in ("top","bottom") and len(r)>max(mount,width,height,angle):
            kind = r[mount].strip().upper()
            try:
                w, h, a = (float(r[k]) for k in (width,height,angle))
                if (kind in ("SMT","DIP") and min(w,h)>0 and
                        all(map(math.isfinite,(x,y,w,h,a))) and (x,y)==(float(r[xi]),float(r[yi]))):
                    body = kind,w,h,a
            except ValueError:
                pass
        components.append(Component(ref, x * fx, y * fy, rot, side, comment, body))
    return components


def parse_centroid(path: str | Path) -> list[Component]:
    source = Path(path)
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    return parse_centroid_text(text, source.name)