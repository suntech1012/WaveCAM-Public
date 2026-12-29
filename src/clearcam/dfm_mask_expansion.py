"""Ordinary pad mask expansion, independent of inter-window bridge width."""
from collections import Counter
from math import isfinite

from shapely import STRtree

from .dfm_company import CANDIDATE, Result
from .dfm_legend_pad import _trust
from .dfm_pad_geometry import ERRORS, expansion, source_lands
from .dfm_pasted_pad import GUARD
from .model import Flash


def inspect(snap, limits):
    low, high = limits["mask_open_min"], limits["mask_open_max"]
    if not (0 < low <= high and isfinite(high)):
        return None
    rows, faces, excluded = [], {}, []
    budget = 250000
    for side in ("top", "bottom"):
        cu, mask = snap.face(side, "线路"), snap.face(side, "阻焊")
        lands = source_lands(snap, side)
        counts = faces[side] = Counter(identified=len(lands), mask_objects=len(mask.shapes))
        def skip(land, why):
            counts[why] += 1
            excluded.append(dict(side=side, xy=land.xy, role=land.role, reason=why))
        if not lands or not _trust(mask, side, "soldermask", "negative") or not mask.shapes:
            for land in lands:
                skip(land, "unverified")
            continue
        if any(o.polarity != "D" for o in mask.layer.flashes + mask.layer.draws + mask.layer.regions):
            for land in lands:
                skip(land, "clear_exposure")
            continue
        # Index every flash, including unclassified and ViaPad, to avoid
        # claiming a window shared with another object as a single opening.
        windows = STRtree([g for g, _ in mask.shapes])
        flashes = STRtree([g for g, obj in cu.shapes if isinstance(obj, Flash)])
        # Only use the polygonal views for rejecting ambiguous topology.
        # Separation must exceed the error on BOTH rendered boundaries.
        margin = 2*max(cu.approximation_mm, mask.approximation_mm) + GUARD
        for land in lands:
            surface = cu.shapes[land.index][0]
            hits = windows.query(surface, predicate="dwithin", distance=margin)
            budget -= 1 + len(hits)
            if budget < 0:
                return None
            if len(hits) != 1:
                skip(land, "multiple" if len(hits) else "no_opening")
                continue
            window, obj = mask.shapes[int(hits[0])]
            if not isinstance(obj, Flash):
                skip(land, "nonflash")
                continue
            adjacent = windows.query(window, predicate="dwithin", distance=margin)
            other = flashes.query(window, predicate="dwithin", distance=margin)
            budget -= len(adjacent) + len(other)
            if budget < 0:
                return None
            if len(adjacent) != 1 or len(other) != 1 or not surface.intersects(window):
                skip(land, "shared_or_ambiguous")
                continue
            try:
                minimum, maximum, normal = expansion(land.obj, obj)
            except ERRORS:
                skip(land, "unsupported")
                continue
            small, large = minimum + GUARD < low, normal - GUARD > high
            counts["measured"] += 1
            counts["below"] += small
            counts["above"] += large
            rows.append(dict(side=side, xy=land.xy, role=land.role, ref=land.obj.component_ref,
                             pin=land.obj.pin_number, min_mm=minimum, max_mm=maximum,
                             max_normal_mm=normal, below=small, above=large))
    return dict(faces=faces, rows=rows, excluded=excluded, min_limit_mm=low, max_limit_mm=high, guard_mm=GUARD)


def _ordinary_witness(row, board, evidence):
    """Require explicit matching ordinary identity and version for a hard negative."""
    rev = (board.reported_job or {}).get("revision")
    if (not rev or evidence.get("board_revision") != rev or evidence.get("cad_workbook_revision", rev) != rev
            or evidence.get("stale") or evidence.get("conflict") or board.reported_job.get("size_state") == "不一致"
            or evidence.get("process", {}).get("mask_openings") is False
            or row["role"] != "SMDPAD" or not row["ref"] or not row["pin"]):
        return False
    matches = [p for p in evidence.get("smd_pads", ()) if p.get("side") == row["side"]
               and (tuple(p.get("xy", ())) == row["xy"]
                    or (p.get("ref"), p.get("pin")) == (row["ref"], row["pin"]))]
    if len(matches) != 1:
        return False
    p = matches[0]
    return (p.get("ordinary") is True and not p.get("exception") and tuple(p.get("xy", ())) == row["xy"]
            and (p.get("ref"), p.get("pin")) == (row["ref"], row["pin"]))


def result(snap, limits, evidence, source, prior):
    try:
        data = inspect(snap, limits)
        if not data or not data["rows"]:
            return prior
        rows = data["rows"]
        low, high = data["min_limit_mm"], data["max_limit_mm"]
        small = [r for r in rows if r["below"]]
        large = [r for r in rows if r["above"]]
        # Hard over-expansion requires the *minimum* to exceed the upper
        # bound. A diagonal corner, special opening or unknown scope cannot fail.
        proven = next((r for r in rows if (r["below"] or r["min_mm"]-GUARD > high)
                       and source.strip() and _ordinary_witness(r, snap.board, evidence)), None)
        worst = proven or min(rows, key=lambda r: min(r["min_mm"]-low, high-r["max_normal_mm"]))
        n = sum(c["identified"] for c in data["faces"].values())
        minimum = min(r["min_mm"] for r in rows)
        maximum = max(r["max_normal_mm"] for r in rows)
        summary = "；".join(f"{side} {c['measured']}/{c['identified']}" for side, c in data["faces"].items())
        status = ("规则判定不符合" if proven else CANDIDATE if small or large or prior.status == CANDIDATE
                  else "已实测·待补证据")
        scope = ("同版明确常规 SMD 焊盘已证实名义扩展越界。" if proven else
                 "实际普通焊盘范围、合并开窗和特殊例外需另核，不能整条判通过。")
        note = (f"{source} / 源焊盘独立开窗连续测量 {len(rows)}/{n}（{summary}），"
                f"低于下限 {len(small)}、边法向高于上限 {len(large)}，其余未唯一对应或未支持 {n-len(rows)}。"
                f"定位 {worst['side']} {worst['role']}，最小外扩 {worst['min_mm']:.6f} mm，"
                f"最大边法向 {worst['max_normal_mm']:.6f} mm，含角点最远 {worst['max_mm']:.6f} mm。"
                f"{scope} 原闪光初筛：{prior.note}")
        return Result(status, note, worst["xy"],
                      f"边缘外扩 {minimum:.6f}–{maximum:.6f} mm（{len(rows)}/{n}）",
                      f"常规 {low:g}–{high:g} mm")
    except ERRORS:
        return prior
