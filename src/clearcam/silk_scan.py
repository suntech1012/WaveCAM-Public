"""Offline reference-designator experiment, not validated placement data."""
from __future__ import annotations
from dataclasses import dataclass
from math import hypot, isfinite
import re
from typing import Iterable
from clearcam.model import Bounds, Point

REF = re.compile(r"(R|C|U|IC|D|VD|LED|L|FB|J|JP|CN|Q|VT|SW|TP|F|K|KA|RV|RN|RP|Y|X|T|P|ZD|RT|NTC|PTC)[0-9]{1,5}[A-Z]?")


@dataclass(frozen=True)
class Hit:
    ref: str
    side: str
    bounds: Bounds
    ocr_score: float


PAIR_PREFIXES = frozenset(("R", "C", "L", "FB", "D", "VD", "LED", "F", "RV", "RT", "NTC", "PTC"))


@dataclass(frozen=True)
class Pad:
    xy: Point
    w: float
    h: float

def candidate_pair(h: Hit, pads: list[Pad]):
    """Near label and plausible paired paste pads, not a confirmed component."""
    m=REF.fullmatch(h.ref)
    if not m or m.group(1) not in PAIR_PREFIXES or h.ocr_score < .86:
        return None
    q=h.bounds
    x=(q.left+q.right)/2; y=(q.bottom+q.top)/2
    def d(p):
        return hypot(max(q.left-p.x,0,p.x-q.right),max(q.bottom-p.y,0,p.y-q.top))
    pairs=[]
    local=[p for p in pads if abs(p.xy.x-x)<=5 and abs(p.xy.y-y)<=5]
    if len(local)>36:
        return None
    for i,a in enumerate(local):
        for b in local[i+1:]:
            if not (.12<=min(a.w,a.h,b.w,b.h) and max(a.w,a.h,b.w,b.h)<=4.0):
                continue
            if abs(a.w-b.w)>.12*max(a.w,b.w) or abs(a.h-b.h)>.12*max(a.h,b.h):
                continue
            dx=abs(a.xy.x-b.xy.x); dy=abs(a.xy.y-b.xy.y)
            if min(dx,dy)>.10:
                continue
            span=max(dx,dy); padlen=a.w if dx>dy else a.h
            if not 1.03*padlen<=span<=min(2.8*padlen+1.0,7.5):
                continue
            pt=Point((a.xy.x+b.xy.x)/2,(a.xy.y+b.xy.y)/2)
            dist=d(pt)
            if dist>max(1.35,min(2.3,span*.85)):
                continue
            others=[o for o in local if o is not a and o is not b and
                    0.82*a.w<=o.w<=1.18*a.w and 0.82*a.h<=o.h<=1.18*a.h and
                    (abs(o.xy.x-pt.x)<max(a.w*.7,dx*.75)+.12 and
                     abs(o.xy.y-pt.y)<max(a.h*.7,dy*.75)+.12)]
            if others:
                continue
            score=dist+.25*hypot(x-pt.x,y-pt.y)
            pairs.append((score,pt,a,b))
    pairs.sort(key=lambda t:t[0])
    if not pairs or (len(pairs)>1 and pairs[1][0]-pairs[0][0]<.52):
        return None
    return pairs[0][1:]

def image_hit(text, score, quad, bounds, scale, side, rotated=False, height=None):
    match = REF.fullmatch(text.strip().upper() if text.isascii() else "")
    if not match or not .68 <= score <= 1 or not isfinite(scale) or scale <= 0:
        return None
    if side not in ("top", "bottom") or len(quad) != 4 or (rotated and not height):
        return None
    points = []
    for x, y in quad:
        if not isfinite(x) or not isfinite(y):
            return None
        x, y = float(x), float(y)
        if rotated:
            x, y = y, height - 1 - x
        # Undo the OCR mirror in board space. Canvas handles its own view transform.
        gx = bounds.right - x / scale if side == "bottom" else bounds.left + x / scale
        points.append(Point(gx, bounds.top - y / scale))
    box = Bounds.from_points(points)
    if not (.1 < box.width < 14 and .1 < box.height < 14):
        return None
    return Hit(match.group(), side, box, score)


def same_label(a: Bounds, b: Bounds):
    overlap = max(0, min(a.right, b.right) - max(a.left, b.left)) * max(
        0, min(a.top, b.top) - max(a.bottom, b.bottom))
    return overlap > .5 * max(a.width * a.height, b.width * b.height)


def dedup(items: Iterable[Hit]):
    kept = {}
    for hit in sorted(items, key=lambda h: -h.ocr_score):
        group = kept.setdefault((hit.ref, hit.side), [])
        if not any(same_label(hit.bounds, other.bounds) for other in group):
            group.append(hit)
    return [hit for group in kept.values() for hit in group]


def scan(board, side, engine):
    """Render only the selected silk, using the worker's private cache."""
    from math import ceil
    from clearcam.render import LayerRenderer

    layer, = board.layers
    if not layer.bounds:
        raise ValueError("silk")
    full = layer.bounds.expand(1.5)
    scale, size, step = 50., 22., 19.
    overlap = size - step
    nx = max(1, ceil((full.width - overlap) / step))
    ny = max(1, ceil((full.height - overlap) / step))
    if nx * ny > 48:
        raise ValueError("limit")

    renderer = LayerRenderer()
    geometry = renderer.geometry(layer)
    hits = []
    for i in range(nx):
        for j in range(ny):
            x = full.left + i * step
            y = full.bottom + j * step
            tile = Bounds(x, y, min(x + size, full.right), min(y + size, full.top))
            for hit in scan_tile(renderer, geometry, tile, scale, side, engine):
                hits.append(hit)
                if len(hits) > 2000:
                    raise ValueError("limit")
    return dedup(hits)


def scan_tile(renderer, geometry, bounds, scale, side, engine):
    import numpy as np
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage

    w, h = round(bounds.width * scale), round(bounds.height * scale)
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise MemoryError()
    image.fill(Qt.GlobalColor.transparent)
    offset = QPointF(-bounds.left * scale, bounds.top * scale)
    renderer.paint_image(image, geometry, scale, offset, cull=bounds, min_width=0.)
    # Native ARGB32 words keep alpha in the high byte on either endian.
    pixels = np.frombuffer(image.constBits(), dtype=np.uint32).reshape(h, w)
    gray = 255 - (pixels >> 24).astype(np.uint8)
    if side == "bottom":
        gray = gray[:, ::-1]
        bounds = Bounds(bounds.left, bounds.bottom, bounds.left + w / scale, bounds.top)
    for turned in (False, True):
        plane = np.rot90(gray, -1) if turned else gray
        data = np.ascontiguousarray(np.repeat(plane[:, :, None], 3, axis=2))
        result = engine(data)
        if result.boxes is None:
            continue
        sh, sw = plane.shape
        for text, score, quad in zip(result.txts, result.scores, result.boxes):
            # Avoid treating a clipped designator as a shorter exact match.
            if any(x < 8 or y < 8 or x > sw - 8 or y > sh - 8 for x, y in quad):
                continue
            hit = image_hit(text, float(score), quad, bounds, scale, side, turned, h)
            if hit:
                yield hit
