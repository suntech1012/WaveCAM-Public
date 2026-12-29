"""Bounded, read-only analysis of normalized Gerber + BOM + CPL design evidence.

See README.md for the frame contract. The CLI reads the two pinned public
fixtures only. There is no model loading, CAD, pose generation or release path.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from math import atan2, degrees, dist, floor, isfinite
from pathlib import Path
import json
import re

from .sop_model_registry import digest
from .sop_structural_model_match import bounds, transform_native_xy

JOIN = 0.002          # mm, reciprocal center coincidence
PITCH = 0.01         # mm, includes every adjacent interval
POSITION = 0.02      # mm, full array residual and CPL coincidence
MARGIN = 0.002       # mm, physical tie band, before any name preference
MAX_SITES = 128
MAX_INSTANCES = 20
MAX_FLASHES = 50000
MAX_REFS = 5000
MAX_CATALOG = 20000
MAX_ALTS = 6
SIDES = {"顶层线路": "top", "底层线路": "bottom", "钻孔": "drill"}
SOURCES = {"gerber", "bom", "cpl"}
POLICY = dict(pose=None, mechanical_anchor=None, pin_map=None, fitted=None,
              pin_map_verified=False, angle_verified=False, exact_3d_allowed=False,
              exact_placement_allowed=False, animation_allowed=False, fit_verified=False,
              assembly_approved=False, production_approved=False)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(x):
    return type(x) in (int, float) and -100000 <= x <= 100000 and isfinite(x)


def point(p):
    return isinstance(p, (tuple, list)) and len(p) == 2 and all(map(number, p))


def label(s):
    return isinstance(s, str) and 0 < len(s) <= 256 and s.strip() == s and s.isprintable()


def valid_sha(s):
    return isinstance(s, str) and re.fullmatch("[a-f0-9]{64}", s) is not None


def xy(f):
    return (f.get("x"), f.get("y"))


def center(points):
    return [sum(v) / len(points) for v in zip(*points)]


def _grid(items):
    bins = defaultdict(list)
    for key, f in items.items():
        cell = tuple(floor(a / JOIN) for a in xy(f))
        bins[cell].append(key)
        require(len(bins[cell]) <= 32, "too many overlapping flashes")

    def near(f):
        x, y = xy(f)
        i, j = floor(x / JOIN), floor(y / JOIN)
        return [k for u in range(i-1, i+2) for v in range(j-1, j+2)
                for k in bins.get((u, v), ()) if dist((x, y), xy(items[k])) <= JOIN]
    return near


def _size_ok(f):
    return all(number(f.get(k)) and f[k] > 0 for k in ("dx", "dy"))


def _pair(hole, hits, pads, degrees):
    """Count *all* possible edges before checking polarity, plating or labels."""
    reasons = []
    if hole.get("plated") is not True:
        reasons.append("npth" if hole.get("plated") is False else "plating_unknown")
    if hole.get("polarity") != "D":
        reasons.append("drill_polarity")
    if (hole.get("shape") != "C" or not _size_ok(hole)
            or hole["dx"] != hole["dy"] or hole.get("slot")):
        reasons.append("unsupported_drill")
    for side, ids in hits.items():
        if len(ids) != 1:
            reasons.append(side + ("_multiple_pads" if ids else "_pad_missing"))
    selected = [pads[k] for ids in hits.values() for k in ids]
    if any(degrees[k] != 1 for ids in hits.values() for k in ids):
        reasons.append("multiple_holes")
    if any(f.get("polarity") != "D" for f in selected):
        reasons.append("pad_polarity")
    if len(selected) == 2 and all(len(v) == 1 for v in hits.values()):
        a, b = selected
        if dist(xy(a), xy(b)) > JOIN:
            reasons.append("pad_center_conflict")
        if any(a.get(k) != b.get(k) for k in ("component_ref", "pin_number", "pad_function")):
            reasons.append("x2_conflict")
        if any(not _size_ok(f) or (_size_ok(hole) and min(f["dx"], f["dy"]) <= hole["dx"])
               for f in selected):
            reasons.append("pad_size_unusable")
        for f in selected:
            if f.get("pad_function") not in ("COMPONENTPAD", ""):
                reasons.append("via_or_other_pad")
            elif f.get("component_ref") and (f["pad_function"] != "COMPONENTPAD"
                                             or not label(f.get("pin_number"))):
                reasons.append("incomplete_x2")
            if any(hole.get(k) and hole[k] != f.get(k) for k in ("component_ref", "pin_number")):
                reasons.append("drill_attribute_conflict")
    return sorted(set(reasons))


def physical_evidence(layers):
    """IDs are zero-based (layer, flash) ordinals in this specific input."""
    require(isinstance(layers, list) and 1 <= len(layers) <= 64, "layer limit or absent")
    sides = {"top": {}, "bottom": {}, "drill": {}}
    counts = Counter()
    refs = defaultdict(set)
    total = 0
    for i, layer in enumerate(layers):
        side = SIDES.get(layer["kind"])
        if not side:
            continue
        require(layer.get("negative") is False, "negative or unknown layer polarity")
        counts[side] += 1
        flashes = layer["flashes"]
        total += len(flashes)
        require(isinstance(flashes, list) and total <= MAX_FLASHES, "flash limit")
        for j, f in enumerate(flashes):
            require(point(xy(f)), "invalid physical center")
            for k in ("component_ref", "pin_number", "pad_function"):
                require(f.get(k) == "" or label(f.get(k)), "invalid normalized attribute")
            sides[side][f"L{i}:F{j}"] = f
            if side != "drill" and f["component_ref"]:
                refs[f["component_ref"]].add(f["pad_function"])
    require(counts["top"] == counts["bottom"] == 1 and counts["drill"] >= 1,
            "unique outer copper layers and drill data required")
    drills = sides.pop("drill")
    pads = {**sides["top"], **sides["bottom"]}
    near = {side: _grid(items) for side, items in sides.items()}
    near_holes = _grid(drills)
    degrees = {k: len(near_holes(f)) for k, f in pads.items()}
    used = set()
    problems = defaultdict(set)
    holes = []
    anonymous = []
    for hid, h in drills.items():
        hits = {s: get(h) for s, get in near.items()}
        ids = hits["top"] + hits["bottom"]
        reasons = _pair(h, hits, pads, degrees)
        row = dict(physical_id=hid, drill_xy_mm=xy(h), diameter_mm=h.get("dx"),
                   plated=h.get("plated"), pad_ids=hits, issues=reasons, state="excluded")
        holes.append(row)
        if reasons:
            if h["component_ref"]:
                problems[h["component_ref"]].update(reasons)
            for k in ids:
                if pads[k]["component_ref"]:
                    problems[pads[k]["component_ref"]].update(reasons)
            continue
        used.update(ids)
        a = pads[ids[0]]
        ref = a["component_ref"] or None
        row.update(state="attributed" if ref else "anonymous", ref=ref,
                   x2_pin=a["pin_number"] or None, pad_function=a["pad_function"] or None,
                   pad_xy_mm={s: xy(pads[v[0]]) for s, v in hits.items()},
                   max_center_error_mm=max(dist(xy(h), xy(pads[k])) for k in ids))
        if not ref:
            anonymous.append(row)
    unmatched = []
    for key, f in pads.items():
        if key not in used and f["pad_function"] == "COMPONENTPAD":
            unmatched.append(dict(id=key, ref=f["component_ref"], pin=f["pin_number"],
                                  xy_mm=xy(f), polarity=f.get("polarity")))
            if f["component_ref"]:
                problems[f["component_ref"]].add("unmatched_component_pad")
    for ref, functions in refs.items():
        if "COMPONENTPAD" in functions and len(functions) > 1:
            problems[ref].add("mixed_pad_functions")
    return dict(drill_count=len(holes), drill_counts=dict(Counter(h["state"] for h in holes)),
                exclusion_counts=dict(Counter(e for h in holes for e in h["issues"])),
                drills=holes, unmatched_component_pads=unmatched,
                ref_issues={k: sorted(v) for k, v in problems.items()},
                anonymous_clusters=_clusters(anonymous))


def measured_pattern(points):
    """Measure complete straight rows or two aligned equal-length rows.

    A diameter of a rectangular array joins opposite corners. Try axes from
    one such corner, project all sites, then check every row and interval.
    No assumed library origin, pin order, pitch, mirror or fitted scale.
    """
    n = len(points)
    if not 2 <= n <= MAX_SITES:
        return None
    require(all(map(point, points)), "invalid array")
    _, a, b = max((dist(p, q), i, j) for i, p in enumerate(points)
                  for j, q in enumerate(points[:i]))
    x, y = points[a]
    options = []
    for j, (u, v) in enumerate(points):
        length = dist((x, y), (u, v))
        rows = 1 if j == b else 2
        cols = n // rows
        if length < 0.1 or cols < 2 or n % rows:
            continue
        c, s = (u-x)/length, (v-y)/length
        projected = sorted(((py-y)*c-(px-x)*s, (px-x)*c+(py-y)*s)
                           for px, py in points)
        groups = [sorted(projected[i:i+cols], key=lambda p: p[1]) for i in range(0, n, cols)]
        levels = [sum(w for w, t in g)/cols for g in groups]
        gap = levels[-1]-levels[0] if rows == 2 else None
        if gap is not None and gap < 0.1:
            continue
        base = sum(g[0][1] for g in groups)/rows
        pitch = (sum(g[-1][1] for g in groups)/rows-base)/(cols-1)
        if pitch < 0.1:
            continue
        err = max(dist((w, t), (level, base+i*pitch))
                  for g, level in zip(groups, levels) for i, (w, t) in enumerate(g))
        steps = [dist(p, q) for g in groups for p, q in zip(g, g[1:])]
        spans = [dist(g[0], g[-1]) for g in groups]
        step_err = max(abs(d-pitch) for d in steps)
        if rows == 2:
            cross = [dist(p, q) for p, q in zip(*groups)]
            step_err = max(step_err, max(abs(d-gap) for d in cross))
            steps.extend(cross)
        if err <= POSITION and step_err <= PITCH:
            options.append(dict(rows=rows, columns=cols, pitch_mm=round(pitch, 8),
                                row_spacing_mm=None if gap is None else round(gap, 8),
                                step_range_mm=[round(min(steps), 9), round(max(steps), 9)],
                                span_range_mm=[round(min(spans), 9), round(max(spans), 9)],
                                axis_deg=round(degrees(atan2(s, c)) % 180, 7) % 180,
                                max_residual_mm=round(err, 9), max_step_error_mm=round(step_err, 9)))
    if not options or max(t["pitch_mm"] for t in options)-min(t["pitch_mm"] for t in options) > PITCH:
        return None
    return min(options, key=lambda t: (t["max_residual_mm"], t["axis_deg"]))


def _clusters(sites):
    """Conservative whole proximity components. Never attach them to a CPL ref."""
    require(len(sites) <= 1024, "anonymous site limit")
    left = set(range(len(sites)))
    result = []
    while left:
        group = [min(left)]
        left.remove(group[0])
        for i in group:
            adj = sorted(j for j in left if dist(sites[i]["drill_xy_mm"], sites[j]["drill_xy_mm"]) <= 5.1)
            group.extend(adj)
            left.difference_update(adj)
        pts = [sites[i]["drill_xy_mm"] for i in group]
        result.append(dict(physical_ids=[sites[i]["physical_id"] for i in group],
                           pattern=measured_pattern(pts), ref=None, identity_verified=False,
                           scope="anonymous_proximity_only"))
    return result


# Only explicit rectangular name tokens are comparable. The cache contains no
# pad coordinates or body/lead data, so these are hints, never model geometry.
GRID = re.compile(r"(?:^|_)([12])x([0-9]{1,3})_P([0-9]{1,3}(?:\.[0-9]{1,6})?)mm(?=_|$)")


def short(name):
    return name.rsplit(":", 1)[-1]


def grid_hint(name):
    found = GRID.findall(short(name))
    if len(found) == 1:
        rows, cols, pitch = found[0]
        return int(rows), int(cols), float(pitch)
    return None


def compatible_name(a, b):
    return a == b or ((":" not in a or ":" not in b) and short(a) == short(b))


def pitch_errors(pattern, pitch):
    """Only single-pitch grids supported. Check both axes and whole row spans."""
    span = pitch*(pattern["columns"]-1)
    return (round(max(abs(d-pitch) for d in pattern["step_range_mm"]), 9),
            round(max(abs(d-span) for d in pattern["span_range_mm"]), 9))


class CandidateIndex:
    """Indexed hints only. Asset paths and links are never opened."""

    def __init__(self, data):
        fps = data["footprints"]
        require(isinstance(fps, dict) and len(fps) <= MAX_CATALOG, "catalog limit")
        self.by_name = defaultdict(list)
        self.by_size = defaultdict(list)
        for name, entry in fps.items():
            require(label(name), "invalid footprint key")
            mount = entry.get("mount") if valid_sha(entry.get("footprint_sha256")) else None
            self.by_name[short(name)].append((name, mount))
            require(len(self.by_name[short(name)]) <= 64, "name collision limit")
            hint = grid_hint(name)
            assets = entry.get("declared_candidates", [])
            if not hint or mount != "DIP":
                continue
            require(isinstance(assets, list) and len(assets) <= 32, "candidate limit")
            ids = {a["asset"]["sha256"] for a in assets
                   if a.get("status") == "candidate_unverified"
                   and valid_sha((a.get("asset") or {}).get("sha256"))}
            if ids:
                require(len(self.by_size[hint[:2]]) < 512, "same-size candidate limit")
                self.by_size[hint[:2]].append(dict(
                    footprint=name, pitch_token_mm=hint[2], footprint_sha256=entry["footprint_sha256"],
                    declared_asset_sha256=sorted(ids)))

    def exact(self, expected):
        return [(n, m) for n, m in self.by_name.get(short(expected), ()) if compatible_name(n, expected)]

    def rank(self, pattern, expected=""):
        """Gate on measured array first. Names cannot break a physical tie."""
        if not pattern:
            return None
        values = []
        excluded = 0
        for item in self.by_size.get((pattern["rows"], pattern["columns"]), ()):
            error, span = pitch_errors(pattern, item["pitch_token_mm"])
            if error > PITCH or span > 2*POSITION:
                excluded += 1
                continue
            values.append(dict(item, pitch_error_mm=error, span_error_mm=span,
                               expected_name=bool(expected and compatible_name(item["footprint"], expected))))
        values.sort(key=lambda t: (t["pitch_error_mm"], not t["expected_name"], t["footprint"]))
        gap = round(values[1]["pitch_error_mm"]-values[0]["pitch_error_mm"], 8) if len(values) >= 2 else None
        return dict(scope="metadata_hints_only", model_geometry_verified=False,
                    compatible_count=len(values), same_size_pitch_rejected=excluded,
                    expected_in_ranking=any(t["expected_name"] for t in values),
                    margin_mm=gap, tie_band_mm=MARGIN, ambiguous=gap is not None and gap <= MARGIN,
                    alternatives=values[:MAX_ALTS])


def source_ids(data):
    sources = data.get("source_hashes") or {}
    require(isinstance(sources, dict), "invalid source metadata")
    return {k: sources[k].get("sha256") if isinstance(sources.get(k), dict) else None
            for k in sorted(SOURCES)}


def _rotate(p, angle, mirror=False, shift=(0, 0)):
    # Reuse only the Euclidean operation. Explicit local Y reflection precedes R.
    return transform_native_xy(p, angle, "bottom" if mirror else "top", shift)


def _forward(p, inst):
    return _rotate(p, inst["rotation_deg"], inst["mirror_y"], inst["translation_mm"])


def _inverse(p, inst):
    x, y = inst["translation_mm"]
    u, v = _rotate((p[0]-x, p[1]-y), -inst["rotation_deg"])
    return u, -v if inst["mirror_y"] else v


def _inside(p, box):
    return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]


def _validate_frame(data, frame, binding):
    """This is a declaration about source coordinates, never a mechanical pose."""
    common = {"claim", "gerber_scope", "cpl_scope", "source_sha256", "input_sha256", "revision",
              "same_revision", "origin_known", "side_known", "rotation_known", "convention"}
    require(isinstance(frame, dict), "invalid_frame")
    panel = frame.get("gerber_scope") == "panel"
    extra = {"panel_confirmed", "board_window_mm", "instances"} if panel else {"transform"}
    require(set(frame) == common | extra, "invalid_frame_fields")
    require(frame["claim"] in ("user_asserted", "test_hypothesis"), "unknown_claim")
    require(frame["gerber_scope"] in ("single", "panel") and frame["cpl_scope"] == "single",
            "unsupported_scope")
    for key in ("gerber_scope", "cpl_scope"):
        require(data.get(key) in (None, frame[key]), "scope_conflict")
    require(frame["convention"] == "mm_top_xy_ccw_from_+X", "unsupported_convention")
    require(frame["source_sha256"] == source_ids(data) and frame["input_sha256"] == binding,
            "stale_frame")
    for key in ("origin_known", "side_known", "rotation_known", "same_revision"):
        require(frame[key] is True, "unconfirmed_" + key)
    rev = data.get("geometry", {}).get("source_revision")
    require(frame["revision"] is None or label(frame["revision"]), "invalid_revision")
    require(not rev or frame["revision"] == rev, "revision_conflict")
    keys = {"rotation_deg", "mirror_y", "translation_mm"}
    if panel:
        require(frame["panel_confirmed"] is True, "unconfirmed_panel")
        instances = frame["instances"]
        require(isinstance(instances, list) and 2 <= len(instances) <= MAX_INSTANCES, "panel_count")
        w = frame["board_window_mm"]
        require(isinstance(w, list) and len(w) == 4 and all(map(number, w))
                and w[0] < w[2] and w[1] < w[3], "invalid_window")
        corners = [(x, y) for x in w[::2] for y in w[1::2]]
    else:
        t = frame["transform"]
        require(isinstance(t, dict) and set(t) == keys, "invalid_transform")
        instances = [dict(t, id="single")]
    seen = set()
    boxes = []
    for t in instances:
        require(isinstance(t, dict) and set(t) == keys | {"id"} and label(t["id"])
                and t["id"].casefold() not in seen, "invalid_or_duplicate_instance")
        seen.add(t["id"].casefold())
        require(type(t["mirror_y"]) is bool and number(t["rotation_deg"])
                and point(t["translation_mm"]), "invalid_rigid_transform")
        if panel:
            box = bounds([_forward(p, t) for p in corners])
            for b in boxes:
                require(any(box[j+2]+JOIN < b[j] or b[j+2]+JOIN < box[j] for j in (0, 1)),
                        "overlapping_instances")
            boxes.append(box)
    return instances


def frame_status(data, frame):
    hashes = source_ids(data)
    binding = digest(data)
    problems = ["invalid_or_missing_" + k for k, sha in hashes.items() if not valid_sha(sha)]
    if set(data.get("source_hashes") or {}) - SOURCES:
        problems.append("not_three_sources")
    if frame is None:
        problems.append("frame_unconfirmed")
    instances = []
    if not problems:
        try:
            instances = _validate_frame(data, frame, binding)
        except ValueError as exc:
            problems.append(str(exc))
    claim = frame.get("claim") if isinstance(frame, dict) else None
    return (dict(input_sha256=binding, source_sha256=hashes,
                 declaration=deepcopy(frame) if instances else None, blockers=problems,
                 frame_verified=False, user_asserted=bool(instances) and claim == "user_asserted",
                 test_only=claim == "test_hypothesis"), instances)


def _site_groups(sites, instances, window):
    """Partition by declared window only, then compare all actual repeats."""
    if len(instances) == 1:
        require(2 <= len(sites) <= MAX_SITES, "unsupported_site_count")
        return [sites]
    require(len(sites) <= MAX_SITES*len(instances), "site_limit")
    groups = [[] for _ in instances]
    for site in sites:
        hits = [i for i, t in enumerate(instances) if _inside(_inverse(site["drill_xy_mm"], t), window)]
        require(len(hits) == 1, "unassigned_panel_site")
        groups[hits[0]].append(site)
    n = len(groups[0])
    require(2 <= n <= MAX_SITES and all(len(g) == n for g in groups), "panel_site_count_conflict")
    base = [_inverse(s["drill_xy_mm"], instances[0]) for s in groups[0]]
    for t, group in zip(instances[1:], groups[1:]):
        used = set()
        for site in group:
            p = _inverse(site["drill_xy_mm"], t)
            hits = [j for j, q in enumerate(base) if dist(p, q) <= JOIN]
            require(len(hits) == 1 and hits[0] not in used, "panel_layout_conflict")
            used.add(hits[0])
            other = groups[0][hits[0]]
            require(site["x2_pin"] == other["x2_pin"] and
                    abs(site["diameter_mm"]-other["diameter_mm"]) <= JOIN, "panel_feature_conflict")
            for side in ("top", "bottom"):
                require(dist(_inverse(site["pad_xy_mm"][side], t),
                             _inverse(other["pad_xy_mm"][side], instances[0])) <= JOIN,
                        "panel_pad_conflict")
    return groups


def _duplicate_refs(refs, records):
    """Check declared IDs independently from the keys used for grouping."""
    owners = Counter(r.casefold() for r in refs)
    for key, row in records.items():
        require(isinstance(row, dict) and isinstance(row.get("cpl_records") or [], list),
                "invalid source record")
        declared = set()
        for rec in [row, row.get("bom") or {}, *(row.get("cpl_records") or [])]:
            require(isinstance(rec, dict), "invalid source record")
            if label(rec.get("ref")):
                declared.add(rec["ref"].casefold())
        owners.update(declared-{key.casefold()})
    return {k for k, n in owners.items() if n > 1}


def _sources(ref, row, catalog):
    """Keep source availability, assembly state and mounting evidence separate."""
    issues = []
    bom = row.get("bom") or {}
    records = row.get("cpl_records") or []
    require(isinstance(bom, dict) and isinstance(records, list), "invalid normalized row")
    cp = records[0] if len(records) == 1 else {}
    if row.get("ref") != ref or (cp and cp.get("ref") != ref) or bom.get("ref", ref) != ref:
        issues.append("reference_conflict")
    if not bom:
        issues.append("missing_bom")
    elif (not isinstance(bom.get("source_rows"), list) or len(bom["source_rows"]) != 1
          or type(bom["source_rows"][0]) is not int or bom["source_rows"][0] < 1
          or ("source_records" in bom and (not isinstance(bom["source_records"], list)
                                         or len(bom["source_records"]) != 1))):
        issues.append("duplicate_or_untraceable_bom")
    if not cp:
        issues.append("duplicate_cpl" if records else "missing_cpl")
    elif (cp.get("side") not in ("top", "bottom") or not point((cp.get("x_mm"), cp.get("y_mm")))
          or not number(cp.get("rotation_raw"))):
        issues.append("invalid_cpl")
    if (row.get("dnp") is not False or any(
            s.get("dnp", False) is not False or s.get("fitted") is False or
            str(s.get("state", "")).strip().casefold() in ("dnp", "dni", "not_fitted", "excluded")
            for s in (row, bom, cp))):
        issues.append("dnp_or_exclusion_unclear")
    if (row.get("status") not in ("unverified", "missing_source", "nominal", None)
            or (row.get("status") == "missing_source" and cp and bom)
            or cp.get("issue") or any(s.get("state") in ("conflict", "invalid", "duplicate")
                                     for s in (cp, bom))):
        issues.append("source_conflict")
    a, b = bom.get("footprint") or "", cp.get("footprint") or ""
    require(all(label(name) or name == "" for name in (a, b)), "invalid footprint")
    if a and b and not compatible_name(a, b):
        issues.append("package_conflict")
        expected = ""
    else:
        expected = a if ":" in a else b or a
    if not expected:
        issues.append("missing_package")
    exact = catalog.exact(expected)
    declared = [s[k] for s in (row, bom, cp) for k in ("mount", "process") if s.get(k) is not None]
    if any(m not in ("DIP", "THT") for m in declared) or any(m != "DIP" for _, m in exact):
        issues.append("unsupported_or_unknown_mount")
    if len(exact) > 1:
        issues.append("ambiguous_package_id")
    basis = "explicit" if declared else "index" if len(exact) == 1 else None
    if "unsupported_or_unknown_mount" in issues:
        basis = None
    warnings = []
    if "PinHeader" in str(bom.get("value")) and "PinSocket" in expected:
        warnings.append("value_header_vs_package_socket")
    if expected and not exact:
        warnings.append("expected_not_in_index")
    info = dict(bom_rows=bom.get("source_rows", []), bom_state=bom.get("state"),
                value=bom.get("value"), bom_package=a or None, cpl_package=b or None,
                cpl_count=len(records), cpl=({k: cp.get(k) for k in
                    ("source_row", "x_mm", "y_mm", "rotation_raw", "side", "state")} if cp else None),
                expected=expected or None, exact_metadata_hits=len(exact),
                dip_mount_basis=basis, warnings=warnings)
    return info, issues


def _compare(pattern, package, group, inst, cpl, window):
    issues = []
    hint = grid_hint(package)
    if not hint:
        issues.append("unsupported_package_pattern")
    elif (pattern["rows"], pattern["columns"]) != hint[:2]:
        issues.append("package_array_mismatch")
    else:
        delta, span = pitch_errors(pattern, hint[2])
        if delta > PITCH or span > 2*POSITION:
            issues.append("package_pitch_mismatch")
    p = cpl["x_mm"], cpl["y_mm"]
    if window and not _inside(p, window):
        issues.append("cpl_outside_window")
    q = _forward(p, inst)
    pts = [h["drill_xy_mm"] for h in group]
    hits = sum(dist(v, q) <= POSITION for v in pts)
    centroid_error = dist(center(pts), q)
    if hits > 1 or (hits == 0 and centroid_error > POSITION):
        issues.append("cpl_location_mismatch")
    # Both local axes are possible. No zero-angle or pin-one convention inferred.
    angle = inst["rotation_deg"] + (-1 if inst["mirror_y"] else 1)*cpl["rotation_raw"]
    axis_error = abs((pattern["axis_deg"]-angle+45) % 90 - 45)
    if axis_error > 0.5:
        issues.append("non_axial_cpl_rotation")
    return dict(instance=inst["id"], physical_ids=[h["physical_id"] for h in group],
                pattern=pattern, cpl_xy_in_gerber_mm=q, side=cpl["side"],
                cpl_axis_deg=angle % 360, local_y_reflected=(cpl["side"] == "bottom") ^ inst["mirror_y"],
                axis_error_mod_90_deg=round(axis_error, 7), coincident_sites=hits,
                nearest_site_mm=round(min(dist(q, p) for p in pts), 8),
                centroid_distance_mm=round(centroid_error, 8), issues=issues)


def analyze(data, index, *, frame=None):
    """Analyze the original normalized document. No mutation or implicit frame."""
    require(not (set(data)-{"source_scope", "source_hashes", "geometry", "layers", "rows",
                            "gerber_scope", "cpl_scope"}), "unsupported source or schema")
    require(label(data.get("source_scope")), "missing scope")
    require(not data.get("geometry", {}).get("preview_only"), "preview only")
    catalog = index if isinstance(index, CandidateIndex) else CandidateIndex(index)
    status, instances = frame_status(data, frame)
    raw = physical_evidence(data.get("layers"))
    sites = defaultdict(list)
    for hole in raw["drills"]:
        if hole.get("ref"):
            sites[hole["ref"]].append(hole)
    records = data.get("rows") or {}
    require(isinstance(records, dict), "invalid rows")
    refs = set(records) | set(sites) | set(raw["ref_issues"])
    require(len(refs) <= MAX_REFS and all(map(label, refs)), "reference limit or format")
    duplicates = _duplicate_refs(refs, records)
    window = frame.get("board_window_mm") if instances else None
    panel = data.get("gerber_scope") == "panel" or (
        isinstance(frame, dict) and frame.get("gerber_scope") == "panel")
    result = {}
    for ref in sorted(refs):
        row = records.get(ref, {})
        require(all(row.get(k) is None for k in ("pose", "pin_map", "candidate_pose", "cad"))
                and not any(row.get(k) for k in ("production_approved", "exact_3d_allowed")),
                "non-raw evidence")
        source, issues = _sources(ref, row, catalog)
        if ref.casefold() in duplicates:
            issues.append("duplicate_ref")
        group = sites.get(ref, [])
        if not group:
            issues.append("no_attributed_sites")
        issues.extend(raw["ref_issues"].get(ref, []))
        issues.extend(status["blockers"])
        groups = []
        if group and (not panel or instances):
            try:
                groups = _site_groups(group, instances or [None], window)
            except ValueError as exc:
                issues.append(str(exc))
        patterns = [measured_pattern([h["drill_xy_mm"] for h in g]) for g in groups]
        if groups and not all(patterns):
            issues.append("irregular_or_ambiguous_array")
        pattern = patterns[0] if patterns and all(patterns) else None
        package = source["expected"] or ""
        suppress = {"dnp_or_exclusion_unclear", "duplicate_ref", "duplicate_cpl",
                    "reference_conflict", "duplicate_or_untraceable_bom", "source_conflict"}
        ranking = None
        if ref not in raw["ref_issues"] and suppress.isdisjoint(issues):
            ranking = catalog.rank(pattern, package)
        checks = []
        if not issues:
            for t, g, pat in zip(instances, groups, patterns):
                check = _compare(pat, package, g, t, source["cpl"], window)
                checks.append(check)
                issues.extend(check["issues"])
        if not issues and checks and source["dip_mount_basis"] is None:
            issues.append("mount_unconfirmed")
        state = "blocked"
        if checks and not issues:
            state = "test_geometry_candidate" if status["test_only"] else "dip_geometry_candidate"
        result[ref] = dict(state=state, blockers=sorted(set(issues)), sources=source,
                           attributed_holes=len(group), physical_ids=[h["physical_id"] for h in group],
                           x2_labels=dict(Counter(h["x2_pin"] for h in group)),
                           pattern=pattern, metadata=ranking, instance_checks=checks,
                           **POLICY)
    counts = dict(refs=len(result), bom_refs=sum(bool(r.get("bom")) for r in records.values()),
                  cpl_records=sum(len(r.get("cpl_records", [])) for r in records.values()),
                  states=dict(Counter(r["state"] for r in result.values())),
                  agreeing_refs=[ref for ref, r in result.items() if r["instance_checks"]
                                 and not any(c["issues"] for c in r["instance_checks"])],
                  candidate_instances=sum(len(r["instance_checks"]) for r in result.values()
                                          if r["state"] != "blocked"))
    return dict(source_scope=data["source_scope"], frame=status, physical=raw, rows=result,
                counts=counts, **POLICY)


# Pins identify the supplied public snapshots, not engineering approval.
PUBLIC = {
    "RP2040": "ddace8870753def57906e862aba6b7e7f35501aee281582f878801ade2eb6554",
    "DRV8313": "baaabcf19222b624bafd078226da6eb8e4599a56cde50b0929548930daa273d0",
}
INDEX_SHA = "195318e5cc3a61d282ddadf866fe75d3fac0bac4555cfec45d253cfaa2fe234c"


def _local(*parts):
    path = Path(".")
    for name in parts:
        require(label(name) and name not in (".", "..") and not re.search(r"[\\/:]", name)
                and not name.endswith("."), "invalid local path")
        path = path / name
        require(not path.is_symlink() and not path.is_junction(), "linked input or output")
    return path


def _read(path, pin, size=None):
    require(path.is_file() and path.stat().st_nlink == 1 and 0 < path.stat().st_size <= 8000000,
            "invalid local file")
    content = path.read_bytes()
    require(sha256(content).hexdigest() == pin and (size is None or len(content) == size),
            f"source mismatch {path}")
    return content


def load_public(board):
    """Check the pinned normalization and original three sources byte for byte."""
    prefix = "public-inputs", board
    data = json.loads(_read(_local(*prefix, "normalized.json"), PUBLIC[board]))
    require(set(data["source_hashes"]) == SOURCES, "wrong sources")
    for item in data["source_hashes"].values():
        path = _local(*prefix, item["file"])
        if item.get("hash_kind") == "canonical_manifest":
            members = item["members"]
            require(path.is_dir() and sorted(p.name for p in path.iterdir()) ==
                    sorted(m["name"] for m in members), "manifest membership mismatch")
            for m in members:
                _read(_local(*prefix, item["file"], m["name"]), m["sha256"], m["bytes"])
            require(sum(m["bytes"] for m in members) == item["bytes"]
                    and digest(members) == item["sha256"], "manifest mismatch")
        else:
            _read(path, item["sha256"], item["bytes"])
    return data


def public_report():
    index = json.loads(_read(_local("official_candidate_index.json"), INDEX_SHA))
    catalog = CandidateIndex(index)
    boards = {}
    for board, pin in PUBLIC.items():
        data = load_public(board)
        original = analyze(data, catalog)
        hypothetical = analyze(data, catalog, frame={
            "claim": "test_hypothesis", "gerber_scope": "single", "cpl_scope": "single",
            "source_sha256": source_ids(data), "input_sha256": digest(data),
            "revision": None, "same_revision": True, "origin_known": True,
            "side_known": True, "rotation_known": True, "convention": "mm_top_xy_ccw_from_+X",
            "transform": {"rotation_deg": 0, "mirror_y": False, "translation_mm": [0, 0]},
        })
        raw = original.pop("physical")
        require(raw == hypothetical.pop("physical"), "frame-dependent raw evidence")
        boards[board] = dict(normalized_sha256=pin, source_hashes=data["source_hashes"],
                             source_scope=data["source_scope"], source_bytes_checked=True,
                             source_revision=data["geometry"]["source_revision"] or None,
                             physical=raw, unconfirmed=original, test_hypothesis=hypothetical)
    return dict(schema="pcba-sop/public-gerber-anchors/1", boards=boards,
                scope="public design evidence only; no CAD; no user assertions",
                official_index=dict(sha256=INDEX_SHA, scope=index["scope"], entries=len(index["footprints"])),
                tolerances_mm=dict(join=JOIN, pitch=PITCH, position=POSITION, ambiguity=MARGIN),
                **POLICY)


if __name__ == "__main__":
    report = public_report()
    out = _local("public-anchor-report.json")
    require(not out.exists() or (out.is_file() and out.stat().st_nlink == 1), "invalid output")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                   encoding="utf-8", newline="\n")
    for name, board in report["boards"].items():
        print(name, board["physical"]["drill_counts"])
        for key in ("unconfirmed", "test_hypothesis"):
            print(key, board[key]["counts"])
