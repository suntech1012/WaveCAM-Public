"""Offline Gerber revision comparison in millimetres (old coordinates are fixed)."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from math import floor, isfinite
from pathlib import Path
import re

from .archive import is_archive, load_archive
from .model import Bounds, Draw, Flash, Layer, Point, arc_bounds_points
from .project import load_directory, load_files

GRID = 1000  # 1 um quantization grid, not a manufacturing tolerance.
ROLE = re.compile(r"(?:%|#@!\s*)TF\.FileFunction,([^*%\r\n]+)", re.I)
DRILL_ROLE = re.compile(r"(?:^|[_.-])(npth|non[_-]?plated|pth|plated)(?=$|[_.-])", re.I)


def load_revision(paths):
    if len(paths) == 1 and is_archive(paths[0]):
        return load_archive(paths[0])
    if len(paths) == 1 and Path(paths[0]).is_dir():
        return load_directory(paths[0])
    if any(is_archive(p) or Path(p).is_dir() for p in paths):
        raise ValueError("每个版本只选择一个压缩包、一个文件夹，或一组独立 Gerber 文件。")
    return load_files(paths)


def layer_identity(layer):
    head = ""
    if layer.source:
        try:
            with layer.source.open("rb") as src:
                head = src.read(65536).decode("ascii", "ignore")
        except OSError:
            pass
    found = ROLE.search(head)
    role = layer.file_function or ([p.strip().casefold() for p in found[1].split(",")] if found else [])
    if role:
        if role[0] == "profile":
            return "板框", ""
        if role[0] == "copper":
            if "top" in role:
                return "顶层线路", ""
            if "bot" in role or "bottom" in role:
                return "底层线路", ""
            if len(role) > 1 and re.fullmatch(r"l\d+", role[1]):
                return "内层线路", str(int(role[1][1:]) - 1)
        names = {"soldermask": "阻焊", "legend": "丝印", "paste": "钢网"}
        if role[0] in names and len(role) > 1:
            side = {"top": "顶层", "bot": "底层", "bottom": "底层"}.get(role[1])
            if side:
                return side + names[role[0]], ""
        if role[0] in {"plated", "nonplated"} and len(role) >= 3:
            if role[3:] and role[3] in {"blind", "buried"}:
                span = f" {role[1]}–{role[2]}"
            else:
                span = ""
            return "钻孔", ("NPTH" if role[0] == "nonplated" else "PTH") + span
    kind = layer.kind
    name = layer.name.casefold()
    suffix = Path(name).suffix
    stem = Path(name).stem
    if kind == "钻孔":
        header = head.upper()
        if "TYPE=NON_PLATED" in header and "TYPE=PLATED" not in header:
            return kind, "NPTH"
        if "TYPE=PLATED" in header and "TYPE=NON_PLATED" not in header:
            return kind, "PTH"
        tag = DRILL_ROLE.search(name)
        return kind, ("NPTH" if "non" in tag[1].lower() or tag[1].lower() == "npth" else "PTH") if tag else "未分型"
    inner = re.fullmatch(r"\.g(\d+)", suffix)
    if inner:
        return "内层线路", str(int(inner[1]))
    if kind == "内层线路" or re.search(r"(?:inner|in|midlayer)[_-]?\d", stem):
        inner = re.search(r"(?:inner|in|copper[_-]?signal|mid[_-]?layer|signal|copper)[_-]?(\d+)(?:[_-]cu)?$", stem)
        return "内层线路", str(int(inner[1])) if inner else "未知：" + name
    if kind == "其他":
        return kind, name
    return kind, ""


def _q(n):
    return round(n * GRID)


def _p(p, dx=0., dy=0.):
    return _q(p.x + dx), _q(p.y + dy)


def _polygon(points):
    # Linear-time canonical cyclic traversal; independent of starting vertex.
    points = tuple(points)
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    n = len(points)
    if not n:
        return ()
    def rotate(seq):
        s = seq + seq
        i, j, k = 0, 1, 0
        while i < n and j < n and k < n:
            a, b = s[i+k], s[j+k]
            if a == b:
                k += 1
                continue
            if a > b:
                i = max(i+k+1, j+1)
            else:
                j = max(j+k+1, i+1)
            k = 0
        start = min(i, j)
        return s[start:start+n]
    return min(rotate(points), rotate(points[::-1]))


def _aperture(ap):
    shape = ap.shape.upper()
    size_x, size_y = _q(ap.size_x), _q(ap.size_y_or_x)
    rot = 0 if shape == "C" else round(ap.rotation % (180 if shape in {"R", "O"} else 360), 6)
    return shape, size_x, size_y, _q(ap.hole), rot, ap.polygon_vertices, ap.macro_geometry


def _key(obj, dx, dy, memo, outline=False):
    def ap_key():
        if outline:
            return ()
        ap = obj.aperture
        aid = id(ap)
        result = memo.get(aid)
        if result is None:
            result = _aperture(ap)
            memo[aid] = result
        return result
    if isinstance(obj, Flash):
        return ("F", _p(obj.center, dx, dy), ap_key(), obj.polarity)
    if isinstance(obj, Draw):
        a, b = _p(obj.start, dx, dy), _p(obj.end, dx, dy)
        arc = ()
        if obj.arc and obj.center is not None:
            cw = obj.clockwise if a <= b else not obj.clockwise
            arc = (_p(obj.center, dx, dy), cw if a != b else False)
        return ("D", min(a,b), max(a,b), arc, ap_key(), obj.polarity)
    return ("R", tuple(sorted(_polygon(_p(p, dx, dy) for p in c)
                              for c in obj.contours)), obj.polarity)


def _objects(layers):
    for layer in layers:
        yield from layer.draws
        yield from layer.flashes
        yield from layer.regions


def _outline_anchor(layers):
    coords = []
    for ob in _objects(layers):
        if isinstance(ob, Draw):
            coords.extend((ob.start, ob.end))
            if ob.center is not None:
                coords.append(ob.center)
        elif not isinstance(ob, Flash):
            for contour in ob.contours:
                coords.extend(contour)
    return (min(p.x for p in coords), min(p.y for p in coords)) if len(coords) >= 6 else None


def _layers(board):
    groups = defaultdict(list)
    for layer in board.layers:
        groups[layer_identity(layer)].append(layer)
    return groups


def suggest_alignment(old, new):
    """Match outline or uniquely corroborated drill-grid translation; no rotation guesses."""
    a, b = old.get(("板框", ""), []), new.get(("板框", ""), [])
    if len(a) == len(b) == 1:
        aa, bb = _outline_anchor(a), _outline_anchor(b)
        if aa is not None and bb is not None:
            dx, dy = aa[0]-bb[0], aa[1]-bb[1]
            if Counter(_key(o,0,0,{},True) for o in _objects(a)) == Counter(
                    _key(o,dx,dy,{},True) for o in _objects(b)):
                return Alignment(dx, dy, "板框几何对齐")
    def hits(groups):
        return {(*_p(f.center), _q(f.aperture.size_x)) for (kind, typ), layers in groups.items()
                if kind == "钻孔" and "–" not in typ for lay in layers for f in lay.flashes
                if f.polarity == "D"}
    a, b = hits(old), hits(new)
    if min(len(a), len(b)) >= 4:
        def anchors(items):
            counts = Counter(p[2] for p in items)
            return sorted(items, key=lambda p: (counts[p[2]], p))[:48]
        aa, bb = anchors(a), anchors(b)
        votes = Counter((x-u,y-v) for x,y,s in aa for u,v,t in bb if s == t)
        shifts = {shift for shift,v in votes.most_common(16) if v >= 3} | {(0,0)}
        scores = sorted(((sum((x+dx,y+dy,t) in a for x,y,t in b), dx, dy)
                         for dx,dy in shifts), reverse=True)
        count,x,y = scores[0]
        unique = count >= max(4, (4*max(len(a),len(b))+4)//5)
        if unique and (len(scores) == 1 or count-scores[1][0] >= max(2, count//10)):
            matched = [(u,v) for u,v,t in b if (u+x,v+y,t) in a]
            p = matched[0]
            q = max(matched, key=lambda v: (v[0]-p[0])**2+(v[1]-p[1])**2)
            if q != p and any((q[0]-p[0])*(r[1]-p[1]) != (q[1]-p[1])*(r[0]-p[0]) for r in matched):
                return Alignment(x/GRID, y/GRID, f"{count} 个钻孔共同对齐")
    return Alignment(0.,0.,"对齐未确认：按原坐标比较，可手动输入偏移", False)


@dataclass(frozen=True)
class Alignment:
    dx: float
    dy: float
    label: str
    confirmed: bool = True


@dataclass
class ChangeArea:
    bounds: Bounds
    removed: int = 0
    added: int = 0


@dataclass
class LayerDelta:
    label: str
    old: tuple
    new: tuple
    removed: int
    added: int
    areas: list[ChangeArea]
    note: str
    incomplete: bool


@dataclass
class Comparison:
    alignment: Alignment
    rows: list[LayerDelta]
    bounds: Bounds
    warnings: tuple[str, ...]


def shift_bounds(b, dx, dy):
    return Bounds(b.left+dx,b.bottom+dy,b.right+dx,b.top+dy)


def _bounds(ob, dx, dy):
    if isinstance(ob, Draw):
        b = Bounds.from_points(arc_bounds_points(ob) if ob.arc else (ob.start,ob.end))
        b = b.expand(ob.aperture.max_radius)
    elif isinstance(ob, Flash):
        p = ob.center
        b = Bounds(p.x,p.y,p.x,p.y).expand(ob.aperture.max_radius)
    else:
        b = Bounds.from_points(p for contour in ob.contours for p in contour)
    return shift_bounds(b,dx,dy) if b else None


def _entries(layers, dx, dy):
    items = {}
    memo = {}
    macro = clear = False
    for o in _objects(layers):
        clear |= o.polarity == "C"
        if isinstance(o, (Draw,Flash)) and o.aperture.shape.upper() == "MACRO" and not o.aperture.macro_geometry:
            macro = True
            continue
        # Redundant identical primitives do not add new geometry.
        items.setdefault(_key(o, dx, dy, memo), o)
    return items, macro, clear


def _group(removed, added, dx, dy):
    cells = {}
    for index, ops in enumerate((removed, added)):
        for ob in ops:
            b = _bounds(ob, dx if index else 0, dy if index else 0)
            if b is None:
                continue
            tile = floor((b.left+b.right)/10), floor((b.bottom+b.top)/10)
            area = cells.get(tile)
            if area is None:
                area = cells[tile] = ChangeArea(b)
            else:
                area.bounds = area.bounds.union(b)
            if index:
                area.added += 1
            else:
                area.removed += 1
    return sorted(cells.values(), key=lambda a: (-(a.removed+a.added), a.bounds.left, a.bounds.bottom))


def compare_boards(old, new, manual=None):
    if not old.layers or not new.layers:
        raise ValueError("旧版和新版都要有可读取的 Gerber 或钻孔图层。")
    a,b = _layers(old),_layers(new)
    alignment = suggest_alignment(a,b) if manual is None else Alignment(*manual, "手动平移（新版→旧版）")
    dx,dy = alignment.dx,alignment.dy
    if not all(isfinite(v) for v in (dx,dy)):
        raise ValueError("无效的平移量。")
    rows = []
    for role, tag in sorted(set(a) | set(b), key=lambda k:(k[0] not in ("板框","顶层线路","底层线路","钻孔"), k[0] != "板框", k)):
        left,right = tuple(a.get((role,tag),())),tuple(b.get((role,tag),()))
        label = f"{role}  {tag}".strip()
        notes = []
        incomplete = False
        if len(left)>1 or len(right)>1:
            notes.append(f"同角色多文件（旧 {len(left)} / 新 {len(right)}），未自动配对")
            rows.append(LayerDelta(label,left,right,0,0,[],"；".join(notes),True))
            continue
        if not left or not right:
            notes.append("旧版缺对应层" if not left else "新版缺对应层")
            incomplete = True
        x,macro_x,clear_x = _entries(left,0,0)
        y,macro_y,clear_y = _entries(right,dx,dy)
        if macro_x or macro_y:
            notes.append("含自定义光圈宏，部分几何未比较")
            incomplete = True
        if clear_x or clear_y or any(l.negative for l in left+right):
            notes.append("含清除极性或负片，不能据此确认等价")
            incomplete = True
        if role == "钻孔" and tag == "未分型":
            notes.append("钻孔未标注镀孔类型")
            incomplete = True
        if role == "其他" or tag.startswith("未知："):
            notes.append("层角色未识别，仅按同名尝试配对")
            incomplete = True
        removed = [o for k,o in x.items() if k not in y]
        added = [o for k,o in y.items() if k not in x]
        if not left or not right:
            # Missing files are not proof the artwork was removed or added.
            removed, added = [], []
        rows.append(LayerDelta(label,left,right,len(removed),len(added),
                               _group(removed,added,dx,dy),"；".join(notes),incomplete))
    bounds = old.bounds
    nb = new.bounds
    if nb:
        nb = shift_bounds(nb,dx,dy)
        bounds = bounds.union(nb) if bounds else nb
    if bounds is None:
        raise ValueError("无法确定图形范围。")
    warnings = tuple(dict.fromkeys(w for board in (old,new) for layer in board.layers for w in layer.warnings))
    return Comparison(alignment,rows,bounds,warnings)
