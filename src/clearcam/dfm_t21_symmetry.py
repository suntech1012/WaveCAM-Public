"""T21.01: proven nominal two-terminal pad symmetry, independent of population."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal
from math import hypot
import re

from shapely.affinity import scale
from shapely.errors import GEOSException

from .dfm_company import Result, CANDIDATE, PENDING
from .dfm_native_smd import inspect_native_smd
from .dfm_native_via_envelope import parts, role
from .dfm_pasted_pad import _gap
from .dfm_t21_scope import current_rows
from .gerber import GerberParser
from .model import Point


def _precision(layer):
    """Accept only a single absolute fixed-point metric format in the actual file."""
    if (layer.negative or layer.file_polarity != "positive"
            or any(o.polarity != "D" for o in layer.flashes + layer.draws + layer.regions)):
        raise ValueError("铜层含非正曝光")
    text = layer.source.read_text(encoding="utf-8-sig")
    parser = GerberParser()
    formats, units = [], []
    for block in parser._blocks(text):
        b = block.upper()
        if b.startswith("%FS"):
            formats.append(b)
        elif b.startswith("%MO"):
            units.append(b)
        elif not b.startswith(("%", "G04")) and re.search(r"G(?:70|71|90|91)|[XY][+-]?\d*\.", b):
            raise ValueError("坐标格式不唯一")
    fmt = re.fullmatch(r"%FSLAX([1-6])([1-7])Y\1\2%", formats[0]) if len(formats) == 1 else None
    if not fmt or units != ["%MOMM%"]:
        raise ValueError("缺少唯一的毫米绝对坐标格式")
    # Do not borrow precision from an unrelated file or an edited in-memory film.
    parsed = parser.parse(text, layer.source.name, layer.source)
    if (parsed.flashes != layer.flashes or parsed.draws != layer.draws
            or parsed.regions != layer.regions or parsed.file_function != layer.file_function
            or parsed.file_polarity != layer.file_polarity or parsed.negative):
        raise ValueError("当前铜图元与源文件不一致")
    return int(fmt[2])


def _pair(a, b):
    """In flash-local coordinates, central inversion about the *pair midpoint*
    maps (A + v) to (B - v). Negation introduces no angular approximation.
    Exact primitive equality with equal radii proves equality of positive unions.
    """
    if a.aperture.hole or b.aperture.hole:
        raise ValueError("复合开孔")
    first, second = parts(a), parts(b)
    if any(_gap(x, y) <= 0 for x in first for y in second):
        raise ValueError("两端焊盘交叠或相切")
    left, right = [parts(replace(f, center=Point(0., 0.))) for f in (a, b)]
    inverse = [(p.radius, scale(p.core, -1, -1, origin=(0., 0.))) for p in right]
    for p in left:
        for i, (radius, core) in enumerate(inverse):
            if p.radius == radius and p.core.equals(core):
                inverse.pop(i)
                break
        else:
            return False
    return not inverse


def _measure(m, flashes, precision):
    side = m["side"]
    pins = m["pins"]
    actual = {f.pin_number: f for s, f in flashes if s == side and role(f) == "SMDPAD"}
    if (m["mount"] != "SMT" or m["dnp"] is not False or len(flashes) != 2
            or len(pins) != 2 or set(actual) != {"1", "2"} or {p["pin"] for p in pins} != set(actual)):
        raise ValueError("引脚对应不唯一")
    for p in pins:
        f = actual[p["pin"]]
        source = [f.center.x, f.center.y]
        # Match EACH axis to its unique nearest source grid point. Merely
        # being within the generic CAD audit's search radius is insufficient.
        if (p["xy"] != source or p["kind"] != "smd" or p["side"] != side or p["ref"] != m["ref"]
                or any(round(x, precision) != y or abs(x-y)*2 >= 10.**-precision
                       for x, y in zip(p["cad_xy"], source, strict=True))):
            raise ValueError("源坐标与 CAD 不对应")
    a, b = actual["1"], actual["2"]
    # Report the residual about the CAD anchor separately from the shape test.
    dx, dy = [float(Decimal(str(u)) + Decimal(str(v)) - 2*Decimal(str(w)))
              for u, v, w in zip(pins[0]["xy"], pins[1]["xy"], m["anchor_xy"], strict=True)]
    return _pair(a, b), hypot(dx, dy), (a.center.x, a.center.y)


def _conflicting_evidence(rows, byref, evidence):
    """An independent fitted list may be a subset, but cannot contradict the design."""
    design = {r["ref"]: r for r in rows}
    seen = set()
    for c in evidence.get("components", []):
        ref = str(c.get("ref", "")).strip().upper()
        if ref in seen or ref not in design:
            return True
        seen.add(ref)
        row = design[ref]
        small = row["classification"] == "small_two_terminal"
        if (c.get("small_two_terminal") not in (None, small)
                or c.get("side") not in (None, row["side"])
                or c.get("lcsc_sku") not in (None, row["sku"])):
            return True
        if small and (c.get("mount") not in (None, "SMT") or c.get("pin_count") not in (None, 2)
                      or "xy" in c and list(c["xy"]) != byref[ref]["anchor_xy"]):
            return True
    seen.clear()
    for p in evidence.get("smd_pads", []):
        ref = str(p.get("ref", "")).strip().upper()
        if ref not in design:
            return True
        if design[ref]["classification"] != "small_two_terminal":
            continue
        key = (ref, str(p["pin"]))
        if key in seen or not any(q["pin"] == key[1] and q["side"] == p["side"] and q["xy"] == list(p["xy"])
                                  for q in byref[ref]["pins"]):
            return True
        seen.add(key)
    return False


def nominal_result(snapshot, inventory, maps, evidence, declared):
    pending = Result(PENDING, "T21.01 需重新核对同版 BOM、SKU 规格、坐标、原生 CAD 完整位号及源铜焊盘。")
    if (snapshot is None or declared is False or evidence.get("stale") or evidence.get("conflict")
            or (snapshot.board.reported_job or {}).get("size_state") == "不一致"):
        return pending
    try:
        rows = current_rows(snapshot.board, inventory, maps)
        if not rows:
            return pending
        counts = Counter(r["classification"] for r in rows)
        targets = {r["ref"]: r for r in rows if r["classification"] == "small_two_terminal"}
        if not targets:
            return pending
        audit = inspect_native_smd(snapshot, inventory)
        if not audit or audit["status"] != "规则判定符合":
            return pending
        byref = {m["ref"]: m for m in maps}
        if (len(byref) != len(maps) or not targets.keys() <= byref.keys()
                or _conflicting_evidence(rows, byref, evidence)):
            return pending
        flashes = defaultdict(list)
        digits = {}
        for side in ("top", "bottom"):
            layer = snapshot.face(side, "线路").layer
            digits[side] = _precision(layer)
            for f in layer.flashes:
                if f.component_ref in targets:
                    flashes[f.component_ref].append((side, f))
        measured, unmatched = [], []
        for ref, row in targets.items():
            m = byref[ref]
            if m["side"] != row["side"]:
                return pending
            paired, residual, pos = _measure(m, flashes[ref], digits[m["side"]])
            measured.append((residual, ref, pos))
            if not paired or not row["cad_symmetric"]:
                unmatched.append((ref, pos))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, GEOSException):
        return pending

    worst, ref, pos = max(measured)
    n = len(measured)
    grids = "、".join(f"{10.**-k:.{k}f}" for k in sorted({digits[r['side']] for r in targets.values()}))
    note = (f"同版 BOM/CAD {len(rows)} 个位号，按 CAD 多引脚排除 {counts['multi_pin']} 个，"
            f"按已核验 SKU 大规格排除 {counts['larger']} 个。0603 及以下两端器件 {n} 个，"
            f"全板 SMD 源焊盘匹配 {audit['verified']}/{audit['total']}。"
            f"按 Gerber 坐标步距 {grids} mm 逐轴核对 CAD 舍入值，"
            f"{sum(d > 0 for d, _, _ in measured)} 对中点与 CAD 基准有非零偏移，"
            f"最大偏移 {worst/2:.7g} mm（{ref}）。绕两端中点 180° 逐一比较正曝光图元及半径。"
            "仅核对名义设计全集，不推断实装、DNP 或制造公差。")
    if unmatched:
        ref, pos = unmatched[0]
        return Result(CANDIDATE, note + f" {ref} 等 {len(unmatched)} 对 CAD 或源图元未能对称配对，需复核。",
                      pos, f"{len(unmatched)}/{n} 对待复核", "两端名义对称")
    return Result("规则判定符合", note, pos, f"{n}/{n} 对；CAD 基准 180° 最大中心残差 {worst:.7g} mm",
                  "两端名义对称")
