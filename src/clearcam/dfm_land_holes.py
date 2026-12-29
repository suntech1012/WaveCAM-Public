"""One same-face source land inventory for PTH, paste and via subchecks.

Coincidence with an untyped plated hole is a geometric fact only. It
does not prove component fitting, the DIP process or an unfilled via.
"""
from collections import Counter
from dataclasses import replace
from math import dist

from shapely import STRtree

from .dfm import collect
from .dfm_drill_report import plating, review_copper, review_drill_geometry
from .dfm_legend_pad import _trust
from .dfm_native_via_envelope import parts
from .dfm_npth_source import _source_role
from .dfm_pad_geometry import ERRORS, expansion, source_lands
from .dfm_pasted_pad import _exact, _gap, GUARD
from .model import Flash

_BUDGET = 400000


def _drills(board):
    copper = review_copper(board)
    n = len(copper)
    if n < 2 or {l.copper_level for l in copper} != set(range(1, n+1)):
        raise ValueError("未核实完整铜叠层")
    layers = review_drill_geometry(board)
    bores = collect(layers)
    if len(bores) != sum(l.object_count for l in board.layers if l.kind == "钻孔"):
        raise ValueError("源孔覆盖不完整")
    for layer in layers:
        for o in layer.flashes + layer.draws:
            plated = plating(layer, o)
            drr = (n == 2 and layer.reported_drill_through and not layer.file_function
                   and layer.reported_drill_plating.get(o.aperture.code) is plated)
            if (type(plated) is not bool or o.polarity != "D" or layer.file_polarity not in ("", "positive")
                    or not (drr or _source_role(layer, o, n)) or layer.drill_span != (1, n)):
                raise ValueError("孔位、镀性或跨度不明确")
            role = layer.native_drill_function.get(o.aperture.code)
            if role == "via" and not plated:
                raise ValueError("非镀孔的用途冲突")
            yield o, _exact(o), ("npth" if not plated else role or "pth_unknown")


def _paste_matches(snap, side, lands):
    """Positive one-to-one paste witness, never an assumption of fitted SMT."""
    paste = snap.face(side, "钢网")
    if not lands or not _trust(paste, side, "paste", "positive"):
        return set()
    cu = snap.face(side, "线路")
    if not paste.shapes or any(o.polarity != "D" for o in
                               paste.layer.draws + paste.layer.regions + paste.layer.flashes):
        return set()
    pads = STRtree([cu.shapes[p.index][0] for p in lands])
    openings = STRtree([g for g, _ in paste.shapes])
    margin = 2*(cu.approximation_mm+paste.approximation_mm)+GUARD
    hits = set()
    for i, land in enumerate(lands):
        if land.role not in ("SMDPAD", "BGAPAD", "PAD_MASTER"):
            continue
        shape = cu.shapes[land.index][0]
        js = openings.query(shape, predicate="dwithin", distance=margin)
        if len(js) != 1:
            continue
        g = paste.shapes[int(js[0])][0]
        if (len(pads.query(g, predicate="dwithin", distance=margin)) == 1
                and len(openings.query(g, predicate="dwithin", distance=margin)) == 1
                and shape.buffer(-margin).intersection(g.buffer(-margin)).area > GUARD**2):
            hits.add(i)
    return hits


def inspect(snap, limits):
    holes = list(_drills(snap.board))
    if not holes:
        return None
    rows, faces, pairs = [], {}, []
    budget = _BUDGET
    for side in ("top", "bottom"):
        lands = source_lands(snap, side)
        if len(lands)*len(holes) > budget:
            return None
        paste = _paste_matches(snap, side, lands)
        counts = faces[side] = Counter(lands=len(lands), pasted=len(paste))
        pasted, drilled = [], []
        # Exclude a bore intersecting more than one source land. A unique
        # native ComponentDrill may be off-center (rounded export); measure
        # that actual offset, never translate the hole to the pad center.
        shapes = [snap.face(side, "线路").shapes[land.index][0] for land in lands]
        index = STRtree(shapes)
        margin = snap.face(side, "线路").approximation_mm + .0001 + GUARD
        for i, land in enumerate(lands):
            features = parts(land.obj)
            budget -= len(features)*len(holes)
            if budget < 0:
                return None
            gaps = [min(_gap(p, h) for p in features) for _, h, _ in holes]
            touches = [j for j, d in enumerate(gaps) if d <= GUARD]
            plated = [j for j in touches if holes[j][2] != "npth"]
            possible = [j for j in plated if holes[j][2] != "component"]
            counts["possible_via_contacts"] += len(possible)
            row = dict(side=side, xy=land.xy, role=land.role, ref=land.obj.component_ref, pin=land.obj.pin_number,
                       pasted=i in paste, gap_mm=max(0., min(gaps)),
                       contacts=[dict(xy=(holes[j][1].point.x, holes[j][1].point.y), kind=holes[j][2])
                                 for j in touches])
            rows.append(row)
            if not touches:
                counts["separate"] += 1
                if i in paste:
                    pasted.append((land, features))
                continue
            if len(touches) != 1 or not plated or land.role not in ("PAD_MASTER", "COMPONENTPAD", "CONNECTORPAD"):
                continue
            o, h, kind = holes[plated[0]]
            if kind == "via" or not isinstance(o, Flash) or not o.aperture.is_round:
                continue
            offset = dist((o.center.x, o.center.y), land.xy)
            if offset and not (kind == "component" and land.role in ("COMPONENTPAD", "CONNECTORPAD")):
                continue
            if len(index.query(h.surface(), predicate="dwithin", distance=margin)) != 1:
                continue
            counts["pth_offset" if offset else "pth_centered"] += 1
            row["offset_mm"] = offset
            row["hole_mm"] = d = 2*h.radius
            row["hole_kind"] = kind
            try:
                ring, _, _ = expansion(o, land.obj)
            except ERRORS:
                continue
            counts["ring_measured"] += 1
            row["min_ring_mm"] = ring
            if ring <= GUARD:
                continue
            drilled.append((land, features))
            if land.obj.aperture.is_round and not land.obj.aperture.macro_geometry:
                add = (limits["dip_ring_add1"] if d <= limits["dip_ring_break1"] else
                       limits["dip_ring_add2"] if d <= limits["dip_ring_break2"] else limits["dip_ring_add3"])
                row["pad_mm"] = land.obj.aperture.size_x
                row["conditional_round_min_mm"] = d+add
                counts["round"] += 1
        # Retain the two independent face minima. Never pair across faces.
        best = None
        for a, fa in pasted:
            for b, fb in drilled:
                budget -= len(fa)*len(fb)
                if budget < 0:
                    return None
                gap = max(0., min(_gap(x, y) for x in fa for y in fb))
                if best is None or gap < best["gap_mm"]:
                    best = dict(side=side, paste_xy=a.xy, pth_xy=b.xy, gap_mm=gap)
        if best:
            pairs.append(dict(best, comparisons=len(pasted)*len(drilled)))
    if not rows:
        return None
    return dict(faces=faces, holes=Counter(k for _, _, k in holes), rows=rows, pairs=pairs,
                land_hole_pairs=len(rows)*len(holes), guard_mm=GUARD)


def supplement(snap, item, prior, limits, facts, thresholds, cache):
    """Enrich existing rows only. Never change a decision or infer applicability."""
    if prior.status not in ("待补证据", "已实测·待补证据", "风险候选", "初筛未发现"):
        return prior
    try:
        if "land_holes" not in cache:
            cache["land_holes"] = None
            cache["land_holes"] = inspect(snap, limits)
        data = cache["land_holes"]
        if not data:
            return prior
        rows = data["rows"]
        note = f"已识别源焊盘 {len(rows)}，与 {sum(data['holes'].values())} 个通孔核对。"
        limit = prior.limit
        if item["id"] == "T21.06":
            unresolved = [r for r in rows if any(h["kind"] in ("via", "pth_unknown") for h in r["contacts"])]
            if not unresolved:
                return prior
            positions = {h["xy"] for r in unresolved for h in r["contacts"] if h["kind"] in ("via", "pth_unknown")}
            text = f"{len(positions)} 孔 / {len(unresolved)} 焊盘层面待核"
            note += (f"明确过孔或用途待核的镀孔与焊盘接触或临界 {text}。"
                     "须确认孔用途及焊盘完整范围，若为过孔再核对网络和塞孔。")
            xy = unresolved[0]["xy"]
        elif item["id"] == "4.6.2e":
            rings = [r for r in rows if "min_ring_mm" in r]
            if not rings:
                return prior
            best = min(rings, key=lambda r: r["min_ring_mm"])
            xy = best["xy"]
            text = (f"源焊盘最小孔环 {best['min_ring_mm']:.6f} mm（{best['side']}，"
                    f"孔 Ø{best['hole_mm']:.6f} mm）")
            rounds = [r for r in rings if "pad_mm" in r]
            note += (f"明确源焊盘与镀通圆孔唯一关联且可测 {len(rings)} 个层面，排除已声明 ViaDrill；"
                     f"其中圆盘 {len(rounds)}，其他外形 {len(rings)-len(rounds)}，"
                     f"按原位计入偏心 {sum(r['offset_mm']>0 for r in rings)} 个。{text}。")
            if rounds:
                q = min(rounds, key=lambda r: r["pad_mm"]-r["conditional_round_min_mm"])
                note += (f"若适用表11普通插件圆盘档，最小裕量处 {q['side']} "
                         f"({q['xy'][0]:.6f}, {q['xy'][1]:.6f}) 孔 Ø{q['hole_mm']:.6f}、"
                         f"盘 Ø{q['pad_mm']:.6f}、参考 ≥{q['conditional_round_min_mm']:.6f} mm。")
            note += "用途未明的 PTH 不认定为 DIP，非圆盘不套圆盘档。"
            if prior.status != "风险候选":
                limit = ("表11普通插件圆盘条件值，见分孔记录" if rounds else "非普通圆盘另核")
                if prior.measured:
                    note += f"另列原几何初筛（独立测点 {prior.xy}）{prior.measured}，{prior.limit or '待核'}。"
                return replace(prior, note=note+" "+prior.note, measured=text, xy=xy,
                               limit=limit, status="已实测·待补证据")
        else:
            side = {"顶层": "top", "底层": "bottom"}.get(facts.wave_side)
            pairs = [p for p in data["pairs"] if not side or p["side"] == side]
            if not pairs:
                return prior
            best = min(pairs, key=lambda p: p["gap_mm"])
            xy = best["paste_xy"]
            text = "同面源焊盘边距 " + " / ".join(f"{p['side']} {p['gap_mm']:.6f} mm" for p in pairs)
            note += (f"逐面对比有独立锡膏且与所有孔分离的焊盘、唯一关联的镀通孔源焊盘，共 {sum(p['comparisons'] for p in pairs)} 对。"
                     f"{text}。表9两档 {thresholds['dip_low']:g}/{thresholds['dip_high']:g} mm 待确认焊接面、"
                     "插件身份及贴片高度后选用，不能将焊盘距离代作本体距离。")
        return replace(prior, note=note+" "+prior.note, measured=text+("；"+prior.measured if prior.measured else ""),
                       limit=limit,
                       xy=prior.xy if prior.status == "风险候选" and prior.xy else xy,
                       status="已实测·待补证据" if prior.status == "待补证据" else prior.status)
    except ERRORS:
        return prior
