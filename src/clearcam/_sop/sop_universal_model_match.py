"""Offline static model evidence. Inputs are normalized millimetres, never CAD.

Only consumes local pinned data. No dynamic loading of repository code, BRep
generation, renderer, or approval path. See ASTRA-MAX-DETAILS.md for contracts.
"""
from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import math
import re
from collections import Counter, defaultdict
from math import atan2, ceil, cos, degrees, dist, floor, hypot, isfinite, sin, sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX_PIN = "252bb665a2a5dfac83db83da3960c3ab5b7320c02e9627a20a4b61c5288d2981"
LICENSE_PIN = "45d2bce75e5a4208f5afb01b8fb2c406e700371c4fe2b5f5cd5c443d46db4d8f"
PUBLIC_PINS = {
    "RP2040": "cc994c94da10a0df6fb1d4a55f803efd5051657839343d9845568b88b15fd6fc",
    "DRV8313": "97a5b155d15a81257e861b1b042e9ad329f240e190e1b7a41d7979304be24fda",
    "Silkscreen": "c61f2c57c4c95f44e0d2df2d60d22ec69910107cdecbb913d54644258db99220",
}
DENIED = dict(production_approved=False, assembly_approved=False, animation_allowed=False,
              manufacturing_allowed=False, automatic_on_board_display=False, rendered=False,
              physical_fit_verified=False, exact_placement_allowed=False, substitutable=False)
JOIN, POSITION, MAX_SITES, MAX_FLASHES = .002, .02, 128, 50000
SIDES = {"顶层线路": "top", "底层线路": "bottom", "钻孔": "drill"}
MIN_REFS, MIN_FRACTION, MIN_GAP, MIN_SEPARATION = 4, .65, 2, 1.0
MAX_VOTERS, MAX_OPTIONS, MAX_SEEDS, MAX_STATES = 256, 1280, 80000, 50000
LIMITS = dict(min_span_mm=10, min_altitude_mm=3, min_diagonal_fraction=.4, min_minor_fraction=.15)


# Adapted pure site/reciprocity routines from sop_gerber_anchors. We consume
# the normalized flashes and ordinal IDs only. No Gerber or drill parser.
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
    require(max(counts["top"], counts["bottom"]) == 1, "absent_or_duplicate_outer_layers")
    drills = sides.pop("drill")
    pads = {**sides["top"], **sides["bottom"]}
    near = {side: _grid(items) for side, items in sides.items()}
    near_holes = _grid(drills)
    degrees = {k: len(near_holes(f)) for k, f in pads.items()}
    used = set()
    problems = defaultdict(set)
    holes = []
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
                ref_issues={k: sorted(v) for k, v in problems.items()})


# Adapted from sop_auto_frame._physical, _vote and the bounded rigid solver.
# Keep the two copper faces on every hole and shape evidence on surface pads.
def _physical(layers, raw):
    """Only X2-attributed flashes. Anonymous geometry cannot be assigned by proximity."""
    problems = defaultdict(set, {k: set(v) for k, v in raw["ref_issues"].items()})
    sites, copper = defaultdict(list), {}
    for i, layer in enumerate(layers):
        side = SIDES.get(layer["kind"])
        if side not in ("top", "bottom"):
            continue
        flashes = {f"L{i}:F{j}": f for j, f in enumerate(layer["flashes"])}
        copper.update(flashes)
        nearby = _grid(flashes)
        for key, f in flashes.items():
            ref = f["component_ref"]
            if not ref:
                continue
            if len(nearby(f)) != 1:
                problems[ref].add("overlapping_copper")
            if (not label(f["pin_number"]) or f.get("polarity") != "D"
                    or f.get("shape") not in ("C", "O", "R", "MACRO")
                    or not _size_ok(f)):
                problems[ref].add("invalid_x2_pad")
            if f["pad_function"] in ("SMDPAD", "HEATSINKPAD"):
                sites[ref].append(dict(id=key, xy=xy(f), pin=f["pin_number"],
                                       side=side, kind="smd", function=f["pad_function"],
                                       size=[f["dx"], f["dy"]], shape=f["shape"]))
            elif f["pad_function"] != "COMPONENTPAD":
                problems[ref].add("unsupported_x2_function")
    for hole in raw["drills"]:
        if not hole.get("ref"):
            continue
        faces = [copper[hole["pad_ids"][s][0]] for s in ("top", "bottom")]
        sites[hole["ref"]].append(dict(id=hole["physical_id"], xy=hole["drill_xy_mm"],
                pin=hole["x2_pin"], drill=hole["diameter_mm"], kind="thru_hole", side=None,
                shape=faces[0]["shape"], pad_ids=hole["pad_ids"],
                copper=[dict(xy=xy(f), shape=f["shape"], size=[f["dx"], f["dy"]])
                        for f in faces]))
    return sites, problems


def bounds(points):
    return [min(x for x,y in points), min(y for x,y in points),
            max(x for x,y in points), max(y for x,y in points)]


def _round_xy(p):
    return [round(x, 9) or 0.0 for x in p]


def _vote(ref, cp, sites, conventions, problems):
    """A reference contributes at most one correspondence, regardless of site count."""
    mode = cp.get("point_kind", "unknown")
    declared = conventions.get("point_kind", "unknown")
    if mode == "unknown":
        mode = declared
    if ((declared != "unknown" and mode != declared) or
            ("anchor_pin" in conventions and "anchor_pin" in cp
             and conventions["anchor_pin"] != cp["anchor_pin"])):
        problems.add("point_convention_conflict")
        return None
    pin = cp.get("anchor_pin", conventions.get("anchor_pin"))
    if mode not in ("unknown", "centroid", "pad", "pin") or (
            (mode == "pin") != (pin is not None)):
        problems.add("invalid_point_convention")
        return None
    if mode == "pin" and (not label(pin) or sum(s["pin"] == pin for s in sites) != 1):
        problems.add("nonunique_documented_anchor")
        return None
    mean = tuple(center([p["xy"] for p in sites]))
    options = []
    if mode in ("unknown", "centroid"):
        options.append(dict(xy=mean, centroid=True, pin=None))
    if mode != "centroid":
        for p in sites:
            if mode == "pin" and p["pin"] != pin:
                continue
            if mode == "unknown" and dist(p["xy"], mean) < 1e-8:
                options[0]["pin"] = p["pin"]
            else:
                options.append(dict(xy=p["xy"], centroid=False, pin=p["pin"]))
    return dict(ref=ref, src=(cp["x_mm"], cp["y_mm"]), options=options,
                point_kind=mode, anchor_pin=pin, mean=mean, sites=sites)


def _apply(t, p):
    c, s, sign, x, y = t
    return (c*p[0]-s*sign*p[1]+x, s*p[0]+c*sign*p[1]+y)


def _transform(t):
    angle = round(degrees(atan2(t[1], t[0])) % 360, 9) % 360
    return dict(rotation_deg=angle, mirror_y=t[2] == -1, translation_mm=_round_xy(t[3:]))


def _fit(pairs, sign):
    """Orthogonal Procrustes in 2-D with a fixed determinant and unit singular values."""
    u, v = center([p for p, q in pairs])
    x, y = center([q for p, q in pairs])
    a = b = 0.0
    for (i, j), (k, l) in pairs:
        a += (i-u)*(k-x) + sign*(j-v)*(l-y)
        b += (i-u)*(l-y) - sign*(j-v)*(k-x)
    norm = hypot(a, b)
    if norm < 1e-10:
        return None
    c, s = a/norm, b/norm
    return c, s, sign, x-c*u+s*sign*v, y-s*u-c*sign*v


def _hits(votes, t, radius=POSITION):
    hits = []
    c, s, sign, x, y = t
    for i, v in enumerate(votes):
        a, b = v["src"]
        px, py = c*a-s*sign*b+x, s*a+c*sign*b+y
        mx, my = v["mean"]
        if abs(px-mx) > v["reach"]+radius or abs(py-my) > v["reach"]+radius:
            continue
        found = [j for j, o in enumerate(v["options"]) if dist((px,py), o["xy"]) <= radius]
        if len(found) == 1:
            hits.append((i, found[0]))
    return tuple(hits)


def _pairs_for(votes, hits):
    return [(votes[i]["src"], votes[i]["options"][j]["xy"]) for i, j in hits]


def _search(votes):
    """Exhaust labelled two-point seeds in both parities, or fail on budget overflow."""
    candidates, seeds, visited = [], 0, set()
    seen = set()
    for a, b in itertools.combinations(votes, 2):
        length = dist(a["src"], b["src"])
        if length < MIN_SEPARATION:
            continue
        for p, q in itertools.product(a["options"], b["options"]):
            if abs(dist(p["xy"], q["xy"])-length) > 2*POSITION:
                continue
            for sign in (1, -1):
                seeds += 1
                require(seeds <= MAX_SEEDS, "registration_search_limit")
                t = _fit([(a["src"], p["xy"]), (b["src"], q["xy"])], sign)
                if t is None or t in seen:
                    continue
                seen.add(t)
                for radius in (POSITION, 2*POSITION):
                    hits = _hits(votes, t, radius)
                    for _ in range(6):
                        if len(hits) < 2 or (sign, hits) in visited:
                            break
                        require(len(visited) < MAX_STATES, "registration_state_limit")
                        visited.add((sign, hits))
                        pairs = _pairs_for(votes, hits)
                        fit = _fit(pairs, sign)
                        if fit is None:
                            break
                        new = _hits(votes, fit)
                        if new == hits:
                            errors = [dist(_apply(fit, x), y) for x, y in pairs]
                            rms = sqrt(sum(e*e for e in errors)/len(errors))
                            candidates.append((fit, hits, rms, max(errors)))
                            break
                        hits = new
    candidates.sort(key=lambda c: (-len(c[1]), c[2], c[3], c[0]))
    return candidates, seeds


def _summary(candidate, votes):
    if candidate is None:
        return None
    t, hits, rms, worst = candidate
    types = Counter("centroid" if votes[i]["options"][j]["centroid"] else "pad" for i, j in hits)
    return dict(transform=_transform(t), support=len(hits), rms_mm=round(rms, 9),
                max_mm=round(worst, 9), hypothesis_counts=dict(types),
                refs=[votes[i]["ref"] for i, _ in hits])


def _spread(pairs, dimensions):
    """Check coverage of the reliable core, not the outermost rejected observations."""
    points = [p for p, q in pairs]
    span, a, b = max((dist(p, q), p, q) for p, q in itertools.combinations(points, 2))
    if span < MIN_SEPARATION:
        return dict(span_mm=span, altitude_mm=0, separated=0, sufficient=False)
    height = max(abs((x-a[0])*(b[1]-a[1])-(y-a[1])*(b[0]-a[0]))/span for x, y in points)
    separate = [a, b]
    for p in sorted(points):
        if all(dist(p, q) >= MIN_SEPARATION for q in separate):
            separate.append(p)
    baseline = max(LIMITS["min_span_mm"], LIMITS["min_diagonal_fraction"]*hypot(*dimensions))
    altitude = max(LIMITS["min_altitude_mm"], LIMITS["min_minor_fraction"]*min(dimensions))
    return dict(span_mm=round(span, 6), altitude_mm=round(height, 6), separated=len(separate),
                required_span_mm=round(baseline, 6), required_altitude_mm=round(altitude, 6),
                sufficient=len(separate) >= MIN_REFS and span >= baseline and height >= altitude)


def _core(votes, hits):
    """Undocumented pad choices need a repeated, unique label. Never assert that label."""
    reliable, labels = [], defaultdict(list)
    for i, j in hits:
        vote, option = votes[i], votes[i]["options"][j]
        if option["centroid"] or vote["point_kind"] == "pin":
            reliable.append((i, j))
        elif sum(p["pin"] == option["pin"] for p in vote["sites"]) == 1:
            labels[option["pin"]].append((i, j))
    if labels:
        most = max(labels.values(), key=len)
        if len(most) >= MIN_REFS:
            reliable.extend(most)
    return sorted(reliable)


def _solve(votes, dimensions):
    require(len(votes) <= MAX_VOTERS and sum(len(v["options"]) for v in votes) <= MAX_OPTIONS,
            "registration_input_limit")
    for v in votes:
        v["reach"] = max(dist(v["mean"], o["xy"]) for o in v["options"])
    candidates, seeds = _search(votes)
    best = candidates[0] if candidates else None
    minimum = max(MIN_REFS, ceil(len(votes)*MIN_FRACTION))
    result = dict(eligible=len(votes), minimum_support=minimum, seeds=seeds,
                  converged_hypotheses=len(candidates), best=_summary(best, votes),
                  runner_up=None, support=0, margin_refs=None, ambiguous=False, blockers=[],
                  numeric_consensus_passed=False)
    if not best:
        result["blockers"].append("no_rigid_consensus")
        return result, None, {}
    t, hits, _, _ = best
    core = _core(votes, hits)
    box = bounds([v["src"] for v in votes])
    corners = list(itertools.product(box[::2], box[1::2]))
    # Incidental pad coincidences may describe a frame, but may not shift its estimate.
    if len(core) >= MIN_REFS:
        refit = _fit(_pairs_for(votes, core), t[2])
        if refit is None or _hits(votes, refit) != hits or any(
                dist(_apply(refit, p), _apply(t, p)) > POSITION for p in corners):
            result["blockers"].append("unstable_core_refit")
        else:
            t = refit
            errors = [dist(_apply(t, p), q) for p, q in _pairs_for(votes, hits)]
            rms = sqrt(sum(e*e for e in errors)/len(errors))
            result["best"] = _summary((t, hits, rms, max(errors)), votes)
            result["fit_basis"] = "independent_core_only"

    def distinct(other):
        return (other[2] != t[2] or any(dist(_apply(t, p), _apply(other, p)) >
                                        2*POSITION for p in corners))

    runner = next((c for c in candidates[1:] if distinct(c[0])), None)
    margin = len(hits)-(len(runner[1]) if runner else 0)
    needed = max(MIN_GAP, ceil(0.12*len(votes)))
    result.update(support=len(hits), runner_up=_summary(runner, votes), margin_refs=margin,
                  required_margin_refs=needed, ambiguous=margin < needed,
                  core_refs=[votes[i]["ref"] for i, j in core], core_support=len(core),
                  core_margin_refs=len(core)-(len(runner[1]) if runner else 0))
    issues = result["blockers"]
    if len(hits) < minimum:
        issues.append("insufficient_consensus")
    if margin < needed:
        issues.append("ambiguous_transform")
    # Neither the majority nor its advantage over a rival may depend on incidental hits.
    if len(core) < minimum:
        issues.append("insufficient_independent_anchors")
    if margin >= needed and result["core_margin_refs"] < needed:
        issues.append("insufficient_independent_margin")
    if len(core) >= MIN_REFS:
        pairs = _pairs_for(votes, core)
        coverage = _spread(pairs, dimensions)
        result["coverage"] = coverage
        if not coverage["sufficient"]:
            issues.append("insufficient_board_span_or_collinear")
        # Hold out a whole reference each time, including all its alternative points.
        checks = []
        for i, (p, q) in enumerate(pairs):
            fit = _fit(pairs[:i]+pairs[i+1:], t[2])
            if fit:
                checks.append(dist(_apply(fit, p), q))
        result["repeatability"] = dict(held_out_refs=len(checks),
                                       worst_prediction_mm=round(max(checks), 9) if checks else None)
        if len(checks) != len(core) or max(checks) > 2*POSITION:
            issues.append("unstable_holdout")
    result["numeric_consensus_passed"] = not issues
    residuals = {}
    selected = dict(hits)
    for i, v in enumerate(votes):
        q = _apply(t, v["src"])
        opt = v["options"][selected[i]] if i in selected else None
        centroid = dist(q, v["mean"])
        pads = [(p["pin"], dist(q, p["xy"])) for p in v["sites"]]
        residuals[v["ref"]] = dict(
            cpl_xy=list(v["src"]), mapped_xy_mm=_round_xy(q), declared_point=v["point_kind"],
            declared_pin=v["anchor_pin"], centroid_xy_mm=_round_xy(v["mean"]),
            centroid_distance_mm=round(centroid, 9),
            nearest_pad_distance_mm=round(min(d for _, d in pads), 9) if pads else None,
            coincident_pad_labels=sorted(pin for pin, d in pads if d <= POSITION),
            vote=bool(opt), core_vote=(i, selected.get(i)) in core,
            hypothesis=("centroid" if opt["centroid"] else "pad") if opt else None,
            residual_mm=round(dist(q, opt["xy"]), 9) if opt else None,
            point_semantics_verified=False)
    result["hypothesis_counts"] = result["best"]["hypothesis_counts"]
    return result, t, residuals


# Bounded footprint reader from sop_auto_frame, shared by SMT and PTH probes.
_TOKEN = re.compile(r'\s+|[()]|"(?:[^"\\\x00-\x1f]|\\["\\])*"|[^\s()"\\\x00-\x1f]+')
_DECIMAL = re.compile(r"-?[0-9]{1,6}(?:\.[0-9]{1,12})?")


def _tree(raw):
    require(isinstance(raw, bytes) and 0 < len(raw) <= 131072, "footprint byte limit")
    text = raw.decode("utf-8", "strict")
    stack, offset, count = [[]], 0, 0
    while offset < len(text):
        match = _TOKEN.match(text, offset)
        require(match is not None, "invalid footprint token")
        offset = match.end()
        token = match[0]
        if token.isspace():
            continue
        count += 1
        require(count <= 32000 and len(token) <= 1024, "footprint token limit")
        if token == "(":
            require(len(stack) < 24, "footprint nesting limit")
            node = []
            stack[-1].append(node)
            stack.append(node)
        elif token == ")":
            require(len(stack) > 1 and stack[-1] and isinstance(stack[-1][0], str),
                    "invalid expression")
            stack.pop()
        else:
            stack[-1].append(json.loads(token) if token.startswith('"') else token)
    require(len(stack) == 1 and len(stack[0]) == 1 and isinstance(stack[0][0], list),
            "invalid footprint root")
    return stack[0][0]


def _children(node, key):
    return [p for p in node if isinstance(p, list) and p[0] == key]


def _one(node, key):
    values = _children(node, key)
    require(len(values) == 1, "missing or repeated " + key)
    return values[0][1:]


def _numbers(node, key, counts):
    values = _one(node, key)
    require(len(values) in counts and all(isinstance(x, str) and _DECIMAL.fullmatch(x)
                                         for x in values), "unsupported " + key)
    nums = [float(x) for x in values]
    require(all(number(x) for x in nums), "number range")
    return nums


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(obj):
    return sha(canonical(obj))


def _json(raw):
    def unique(pairs):
        d = dict(pairs)
        require(len(d) == len(pairs), "duplicate_json_field")
        return d

    def reject(_):
        raise ValueError("nonfinite_json")
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=reject)


def _local(root, rel):
    # Never treat a library link, an absolute path, an ADS or a junction as a filename.
    require(label(rel) and not re.search(r'[:\\\x00-\x1f<>|"?*]', rel), "unsafe_relative_path")
    root = Path(root)
    path = root
    for name in rel.split("/"):
        require(name not in ("", ".", "..") and not name.endswith((" ", ".")) and
                not re.fullmatch(r"(?i)(con|nul|prn|aux|com\d|lpt\d)(\..*)?", name), "unsafe_path_part")
        path = path / name
        require(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)(),
                "link_not_allowed")
    require(path.resolve().is_relative_to(root.resolve()), "outside_root")
    return path


def checked(root, rel, pin, limit=64 << 20, size=None):
    require(valid_sha(pin), "missing_or_invalid_hash")
    path = _local(root, rel)
    require(path.is_file(), "file_missing")
    require(0 < path.stat().st_size <= limit, "file_size_limit")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    require(0 < len(raw) <= limit and (size is None or type(size) is int and len(raw) == size),
            "size_mismatch")
    require(sha(raw) == pin, "sha256_mismatch")
    return raw


def _verify_sources(data, root):
    records = data["source_hashes"]
    require(set(records) in ({"gerber", "bom", "cpl"}, {"gerber", "bom"}), "source_set")
    blobs = {}
    for key, rec in records.items():
        try:
            if "members" not in rec:
                blobs[key] = checked(root, rec["file"], rec["sha256"], size=rec["bytes"])
                continue
            entries = rec["members"]
            require(key == "gerber" and 0 < len(entries) <= 1024 and
                    digest(entries) == rec["sha256"], "directory_manifest_hash")
            folder = _local(root, rec["file"])
            names = [e["name"] for e in entries]
            require(len(names) == len(set(names)) and folder.is_dir() and
                    sorted(names) == sorted(f.name for f in folder.iterdir()), "directory_members")
            total = sum(len(checked(folder, e["name"], e["sha256"], size=e["bytes"])) for e in entries)
            require(total == rec["bytes"], "directory_size")
        except (KeyError, OSError, ValueError, TypeError) as e:
            raise ValueError(f"{key}_source_invalid:{e}") from e
    return blobs


def _pads(root, mount):
    """sop_smt_candidate_audit.read_footprint + auto_frame.parse_footprint restrictions."""
    attrs = _one(root, "attr")
    marker = {"SMT": "smd", "DIP": "through_hole"}.get(mount)
    require(marker in attrs and len(set(attrs) & {"smd", "through_hole"}) == 1, "mount_unverified")
    pads = []
    for node in _children(root, "pad"):
        pin, kind, shape = node[1:4]
        layers = _one(node, "layers")
        if kind == "smd" and set(layers) == {"F.Paste"}:
            continue
        require(label(pin) and shape in ("rect", "circle", "roundrect", "oval"), "unsupported_pad")
        if mount == "DIP":
            require(kind == "thru_hole" and "*.Cu" in layers, "mixed_or_partial_copper")
            drill, = _numbers(node, "drill", (1,))
            if _children(node, "remove_unused_layers"):
                require(_one(node, "remove_unused_layers") == ["no"], "partial_copper")
        else:
            require(kind == "smd" and "F.Cu" in layers and "B.Cu" not in layers and
                    not _children(node, "drill"), "mixed_mount")
            drill = None
        at = _numbers(node, "at", (2, 3))
        size = _numbers(node, "size", (2,))
        require(min(size) > 0 and (drill is None or 0 < drill < min(size)), "bad_pad_size")
        require(all(dist(q["xy"], at[:2]) > JOIN for q in pads), "duplicate_site")
        require(not any(_children(node, k) for k in ("offset", "chamfer", "rect_delta", "primitives")),
                "unsupported_pad_geometry")
        pads.append(dict(pin=pin, kind=kind, shape=shape, xy=at[:2], size=size,
                         drill=drill, rotation=at[2] if len(at) == 3 else 0))
    require(0 < len(pads) <= MAX_SITES, "invalid_site_count")
    return pads


def _package(raw, name, mount):
    root = _tree(raw)
    require(root[:2] == ["footprint", name.split(":")[1]] and _one(root, "layer") == ["F.Cu"]
            and not _children(root, "at"), "footprint_identity_or_layer")
    models = {}
    for node in _children(root, "model"):
        require(isinstance(node[1], str) and re.fullmatch(
            r"\$\{KICAD10_3DMODEL_DIR\}/[^{}]+\.(?:step|stp)", node[1], re.I), "model_reference")
        path = node[1].split("/", 1)[1]
        require(path not in models, "duplicate_model_declaration")
        models[path] = len(node) == 5 and all(
            _numbers(_one(node, k), "xyz", (3,)) == [v] * 3
            for k, v in (("offset", 0), ("rotate", 0), ("scale", 1)))
    descr = _one(root, "descr")[0] if _children(root, "descr") else ""
    try:
        pads = _pads(root, mount)
        issue = None
    except (IndexError, TypeError, ValueError) as e:
        pads, issue = [], str(e)
    return dict(models=models, pads=pads, pad_issue=issue, description=descr)


def _name(value):
    """Canonical KiCad lib:part or lib.pretty/part.kicad_mod, with no suffix search."""
    s = str(value or "").strip()
    if not s or len(s) > 256 or not s.isprintable():
        return ""
    s = re.sub(r"(?i)\.pretty[/\\]", ":", s)
    s = re.sub(r"(?i)\.kicad_mod$", "", s)
    if s.count(":") > 1 or "/" in s or "\\" in s or not all(x.strip() for x in s.split(":")):
        return ""
    return re.sub(r"\s*([:_-])\s*", r"\1", s).casefold()


def _token(s):
    return s.strip().casefold() if isinstance(s, str) else ""


class TrueColorCache:
    """Read-only v39 manifest adapter. No inferred color, mesh generation or inherited pose."""

    def __init__(self, root, manifest_pin):
        self.root, self.pin = Path(root), manifest_pin
        self.entries = defaultdict(list)
        for rec in _json(checked(root, "manifest.json", manifest_pin, 8 << 20)).values():
            require(valid_sha(rec.get("source_sha256")), "unbound_mesh")
            self.entries[rec["source_sha256"]].append(rec)

    def lookup(self, source_sha256):
        matches = self.entries.get(source_sha256, [])
        if not matches:
            return dict(status="NOT AVAILABLE", reason="true_color_cache_miss")
        try:
            require(len(matches) == 1, "ambiguous_mesh")
            meta, = matches
            obj = _json(checked(self.root, meta["path"], meta["sha256"]))
            require(obj["source_sha256"] == source_sha256 and obj["production_approved"] is False and
                    obj["exact_mpn_verified"] is False, "color_source_mismatch")
            palette = obj["palette_face_counts"]
            require(palette == meta["palette_face_counts"] and all(
                re.fullmatch(r"rgb_[0-9a-f]{6}", k) and type(n) is int and n > 0
                for k, n in palette.items()) and
                sum(palette.values()) == meta["face_count"] == obj["actual_color_face_count"],
                "color_binding_mismatch")
            v = obj["vertices"]
            require(v and all(len(p) == 3 and all(map(number, p)) for p in v), "bad_vertex")
            require(obj["faces"] and all(mat in palette and len(ids) == len(set(ids)) == 3 and
                    all(type(i) is int and 0 <= i < len(v) for i in ids) for mat, ids in obj["faces"]),
                    "bad_color_face")
            bb = [fn(axis) for fn in (min, max) for axis in zip(*v)]
            require(len(obj["bounds_mm"]) == 6 and all(number(a) and abs(a-b) < .015
                    for a,b in zip(obj["bounds_mm"], bb)), "mesh_bounds_mismatch")
            return dict(status="CACHE_VERIFIED", path=meta["path"], sha256=meta["sha256"],
                        source_sha256=source_sha256, manifest_sha256=self.pin)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as e:
            return dict(status="NOT AVAILABLE", reason=str(e))


class Library:
    """Read the pinned inventory once. Footprint and STEP reads are per analysis/query."""

    def __init__(self, index_path, index_sha256, footprint_root, model_root, *, colors=None):
        path = Path(index_path)
        index = _json(checked(path.parent, path.name, index_sha256))
        require(index["schema"] == "pcba-sop/official-cache-index/1" and
                index["version"] == "10.0.4" and index["production_approved"] is False, "index_profile")
        self.pin, self.index = index_sha256, index
        self.footprints, self.models = Path(footprint_root), Path(model_root)
        self.colors = colors
        self.names = defaultdict(list)
        self.chips, self.cans, self.grids = defaultdict(list), [], defaultdict(list)
        for k, entry in index["footprints"].items():
            require(k.count(":") == 1, "invalid_index_name")
            lib, short = k.split(":")
            for key in (_name(k), _name(short)):
                if key:
                    self.names[key].append(k)
            # Inventory tokens are retrieval hints only. Verify local bytes and physical layout later.
            if entry["mount"] == "SMT":
                chip = re.fullmatch(r"(C|R|LED|Fuse|L)_(\d{4})_\d{4}Metric(?:_Pad.*_HandSolder)?", short)
                if chip:
                    self.chips[chip.groups()].append(k)
                if lib == "Capacitor_SMD" and re.fullmatch(r"CP_Elec_\d+(?:\.\d+)?x\d+(?:\.\d+)?", short):
                    self.cans.append(k)
            elif entry["mount"] == "DIP":
                grid = re.fullmatch(r"(PinHeader|PinSocket)_(\d)x(\d+)_P([\d.]+)mm_(Vertical|Horizontal)", short)
                if grid:
                    self.grids[int(grid[2])*int(grid[3])].append((float(grid[4]), k))
        self.reset()

    def reset(self):
        self.cache, self.assets = {}, {}
        self.issue = None
        try:
            checked(self.footprints, "LICENSE.md", LICENSE_PIN, 65536)
            checked(self.models, "LICENSE.md", self.index["model_license_sha256"], 65536)
        except (KeyError, OSError, ValueError) as e:
            self.issue = "license:" + str(e)

    def _asset(self, entry):
        asset = entry.get("asset") or {}
        path, pin = entry.get("path"), asset.get("sha256")
        require(entry.get("status") == "candidate_unverified", "unexpected_candidate_status")
        require(valid_sha(pin), "no_indexed_step_hash")
        require(path == asset.get("path") and path in self.index["models_by_sha256"].get(pin, []),
                "step_inventory_conflict")
        require(asset.get("archive_sha256") == self.index["model_archive_sha256"] and
                asset.get("source") == self.index["model_source"], "step_archive_conflict")
        if (path, pin) not in self.assets:
            raw = checked(self.models, path, pin, size=asset["bytes"])
            require(raw.lstrip().startswith(b"ISO-10303-21;") and
                    b"END-ISO-10303-21;" in raw[-512:], "invalid_step_envelope")
            self.assets[path, pin] = (self.colors.lookup(pin) if self.colors else
                                      dict(status="NOT AVAILABLE", reason="no_true_color_cache"))
        return self.assets[path, pin]

    def probe(self, name):
        if name in self.cache:
            return self.cache[name]
        entry = self.index["footprints"].get(name)
        base = dict(footprint=name, status="NOT AVAILABLE", footprint_bytes_checked=False,
                    step_bytes_checked=False)
        try:
            require(self.issue is None, self.issue)
            require(entry is not None, "not_indexed")
            base.update(footprint_sha256=entry["footprint_sha256"], mount=entry["mount"])
            lib, short = name.split(":")
            path = entry["footprint_path"]
            require(path == f"{lib}.pretty/{short}.kicad_mod", "noncanonical_footprint_path")
            raw = checked(self.footprints, path, entry["footprint_sha256"], 131072)
            base["footprint_bytes_checked"] = True
            info = _package(raw, name, entry["mount"])
            require(0 < len(entry["declared_candidates"]) <= 32, "no_or_excess_model_references")
        except (KeyError, TypeError, ValueError, OSError, IndexError) as e:
            info = dict(pads=[], pad_issue="footprint_unavailable", description="", models={})
            base["reason"] = "footprint:" + str(e)
        results = []
        for rec in (entry or {}).get("declared_candidates", [])[:32] or [{}]:
            path = rec.get("path")
            item = dict(base, path=path, source_sha256=(rec.get("asset") or {}).get("sha256"))
            if "reason" not in item:
                try:
                    require(path in info["models"], "model_declaration_mismatch")
                    require(info["models"][path], "non_default_model_transform")
                    color = self._asset(rec)
                    item.update(status="AVAILABLE", step_bytes_checked=True, true_color=color)
                except (KeyError, ValueError, TypeError, OSError) as e:
                    item["reason"] = "step:" + str(e)
            results.append(item)
        self.cache[name] = info, results
        return info, results


# Trust is injected at the RuntimeLibrary boundary, never discovered in value,
# SKU, part suffix, drawing appearance or a candidate STEP filename.
class Rules:
    def __init__(self, authority="", *, references=None, manufacturers=None, packages=None,
                 mpns=(), alternatives=()):
        self.authority = authority
        self.references = self._aliases(references, _token)
        self.manufacturers = self._aliases(manufacturers, _token)
        self.packages = self._aliases(packages, _name)
        self.mpns, self.alternatives = list(mpns), list(alternatives)
        if any((self.references, self.manufacturers, self.packages, self.mpns, self.alternatives)):
            require(label(authority), "alias_authority_required")
        for link in self.mpns + self.alternatives:
            require(label(link["evidence"]) and valid_sha(link["sha256"]) and
                    _name(link["footprint"]).count(":") == 1, "unbound_alias")
        for link in self.mpns:
            require(label(link["manufacturer"]) and label(link["mpn"]), "mpn_identity_required")
        for link in self.alternatives:
            require(_name(link["package"]) and label(link["body_evidence"]), "body_provenance_required")

    @staticmethod
    def _aliases(aliases, key):
        result = {}
        for a,b in (aliases or {}).items():
            x, y = key(a), key(b)
            require(x and y and x not in result and x != y, "ambiguous_alias")
            result[x] = y
        require(not set(result).intersection(result.values()), "alias_chain_or_cycle")
        return result

    def ref(self, value):
        k = _token(value)
        return self.references.get(k, k)

    def maker(self, value):
        k = _token(value)
        return self.manufacturers.get(k, k)

    def package(self, value):
        k = _name(value)
        return self.packages.get(k, k)


def _tables(blobs, rules):
    """Exact header/row joins for these exports, supplement only fields omitted by normalization."""
    tables = {}
    for key in ("bom", "cpl"):
        if key not in blobs:
            continue
        reader = csv.DictReader(io.StringIO(blobs[key].decode("utf-8-sig"), newline=""), strict=True)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), "csv_headers")
        column = next((x for x in ("Designator", "Reference", "Ref") if x in reader.fieldnames), None)
        require(column, "csv_reference_header")
        rows = defaultdict(list)
        for i, row in enumerate(reader, 2):
            require(None not in row and None not in row.values(), "bad_csv_record")
            refs = []
            for token in row[column].split(","):
                token = token.strip()
                span = re.fullmatch(r"([A-Za-z]+)([1-9]\d*)-\1([1-9]\d*)", token) if key == "bom" else None
                if span:
                    start, end = int(span[2]), int(span[3])
                    require(0 < end-start < 5000 and "Qty" in row, "ambiguous_designator_range")
                    refs.extend(span[1]+str(i) for i in range(start, end+1))
                else:
                    refs.append(token)
            if key == "bom" and "Qty" in row:
                require(row["Qty"].strip() == str(len(refs)), "bom_quantity_mismatch")
            for ref in refs:
                require(rules.ref(ref), "empty_csv_ref")
                rows[rules.ref(ref)].append((i, row))
        tables[key] = rows
    return tables


def _present(v):
    return isinstance(v, str) and _token(v) not in {"", "-", "~", "n/a", "none", "null", "?"}


def _csv_join(tables, key, bom, records, issues):
    if not tables:
        return
    br = tables["bom"].get(key, [])
    cr = tables.get("cpl", {}).get(key, [])
    if [i for i,_ in br] != bom.get("source_rows", []) or (
            [i for i,_ in cr] != [cp.get("source_row") for cp in records]):
        issues.add("raw_reference_row_conflict")
        return
    if len(br) == 1:
        row = br[0][1]
        for field, column in (("value", "Value"), ("value", "Comment"), ("sku", "LCSC"),
                              ("sku", "JLCPCB Part #"), ("mpn", "MPN"), ("footprint", "Footprint"),
                              ("material", "Material"), ("manufacturer", "Manufacturer")):
            if column in row:
                raw = row[column].strip()
                if _present(bom.get(field)) and raw != bom[field]:
                    issues.add("raw_bom_" + field + "_conflict")
                elif _present(raw):
                    bom[field] = raw
        if "Comment" in row:
            bom["comment"] = row["Comment"]
    if len(cr) == 1:
        rec, row = records[0], cr[0][1]
        for key, a, b in (("x_mm", "PosX", "Mid X"), ("y_mm", "PosY", "Mid Y"),
                          ("rotation_raw", "Rot", "Rotation")):
            if not number(rec.get(key)) or not abs(float(row.get(a, row.get(b))) - rec[key]) <= 1e-7:
                issues.add("raw_cpl_" + key + "_conflict")
        if (_token(row.get("Side", row.get("Layer"))) != rec.get("side") or
                _name(row.get("Package")) != _name(rec.get("footprint"))):
            issues.add("raw_cpl_package_or_side_conflict")
        if _present(row.get("Val")):
            if _present(bom.get("value")) and row["Val"].strip() != bom["value"]:
                issues.add("raw_bom_cpl_value_conflict")
            rec["value"] = row["Val"].strip()


DNP = re.compile(r"(?i)(?<![a-z0-9])(?:dnp|dni|dnf|not[ _-]fitted|do not populate)(?![a-z0-9])")
FEATURE = re.compile(r"(?i)^(?:mountinghole|testpoint|solderjumper|fiducial)(?:$|[ _.-])")


def _identity(ref, raw, rules, tables, duplicate_ref, duplicate_cp):
    bom = dict(raw.get("bom") or {})
    records = [dict(c) for c in raw.get("cpl_records", [])]
    cp = records[0] if len(records) == 1 else {}
    key, issues, excluded = rules.ref(ref), set(), set()
    _csv_join(tables, key, bom, records, issues)
    if not re.fullmatch(r"[a-z][a-z0-9_.+-]{0,62}\d[a-z0-9_.+-]*", key) or (
            rules.ref(raw.get("ref")) != key or any(rules.ref(c.get("ref")) != key for c in records)):
        issues.add("invalid_or_conflicting_reference")
    if duplicate_ref or duplicate_cp:
        issues.add("ambiguous_reference_or_cpl_row")
    if not raw.get("bom"):
        excluded.add("missing_bom")
    elif len(bom.get("source_rows", [])) != 1:
        issues.add("multiple_or_missing_bom_rows")
        if not bom.get("source_rows"):
            excluded.add("no_bom_row_provenance")
    if len(records) > 1:
        issues.add("multiple_cpl_records")
    if any(type(i) is not int or i < 1 for i in bom.get("source_rows", [])) or any(
            type(cp.get("source_row")) is not int or cp["source_row"] < 1 for cp in records):
        issues.add("invalid_source_row")
    revisions = {str(r["revision"]).strip() for r in (raw, bom, *records) if r.get("revision")}
    if len(revisions) > 1:
        issues.add("revision_conflict")
    for r in (raw, bom, *records):
        if r.get("revision_conflict") is True or r.get("wrong_revision") is True:
            issues.add("revision_conflict")
        if r.get("fitted") is not None and type(r["fitted"]) is not bool:
            issues.add("invalid_fitted_state")
        if (r.get("dnp") is True or r.get("fitted") is False or r.get("excluded") is True or
                any(DNP.search(str(r.get(k, ""))) for k in
                    ("value", "mpn", "material", "description", "comment", "state", "status"))):
            excluded.add("dnp_or_not_fitted")
        if any(re.search("conflict|wrong_revision|mismatch|ambiguous|duplicate|invalid", _token(r.get(k)))
               for k in ("state", "status", "upstream_status", "issue")):
            issues.add("source_conflict")
        if r.get("issue") and raw.get("bom"):
            issues.add("upstream_issue")
    if any(FEATURE.match(str(v or "")) for v in (bom.get("value"), bom.get("footprint"), cp.get("footprint"))):
        excluded.add("board_feature")
    if raw.get("bom") and not any(_present(bom.get(k)) for k in ("mpn", "material", "sku", "value", "footprint")):
        excluded.add("no_bom_identity")
    a, b = rules.package(bom.get("footprint")), rules.package(cp.get("footprint"))
    if any(_present(v) and not _name(v) for v in (bom.get("footprint"), cp.get("footprint"))):
        issues.add("invalid_package_name")
    if a and b and a != b and ((":" in a and ":" in b) or a.split(":")[-1] != b.split(":")[-1]):
        issues.add("bom_cpl_package_conflict")
    for field, other in (("sku", "lcsc_sku"), ("sku", "sku"), ("mpn", "mpn"),
                         ("material", "material"), ("manufacturer", "manufacturer"), ("value", "value")):
        f = rules.maker if field == "manufacturer" else (str.strip if field == "value" else _token)
        if _present(bom.get(field)) and _present(cp.get(other)) and f(bom[field]) != f(cp[other]):
            issues.add("bom_cpl_" + field + "_conflict")
    for rec in bom.get("source_records", []):
        for field in ("mpn", "sku", "material", "value", "footprint", "manufacturer"):
            for cell in rec.get("fields", {}).get(field, []):
                if _present(cell.get("raw")) and cell["raw"].strip() != bom.get(field):
                    issues.add("bom_field_conflict:" + field)
    result = {k:bom.get(k) for k in ("manufacturer", "mpn", "material", "sku", "value", "comment", "footprint")}
    result.update(bom_rows=bom.get("source_rows", []), cpl_rows=[r.get("source_row") for r in records],
                  cpl_footprint=cp.get("footprint"), cpl_value=cp.get("value"), cpl_sku=cp.get("lcsc_sku"),
                  fitted=raw.get("fitted"), package_key=a if ":" in a else b or a,
                  ref_key=key, upstream_status=raw.get("upstream_status"), cpl_present=bool(records))
    return result, cp, issues, excluded


def _frame_inputs(data, has_cp):
    g = data["geometry"]
    blocks = set()
    if g.get("normalized_coordinate_unit") != "mm" or (has_cp and g.get("upstream_cpl_unit") != "mm"):
        blocks.add("unit_not_verified_mm")
    if data.get("gerber_scope") != "single" or (
            (has_cp or "cpl" in data["source_hashes"]) and data.get("cpl_scope") != "single"):
        blocks.add("single_panel_scope_unresolved")
    if g.get("panel_instances") or data.get("panel_instances") or g.get("panelized") is True:
        blocks.add("single_panel_scope_unresolved")
    if g.get("preview_only") is True:
        blocks.add("preview_only")
    revisions = {str(x).strip() for x in (g.get("source_revision"), g.get("declared_revision"),
                 *(v.get("revision") for v in data["source_hashes"].values())) if x}
    if len(revisions) > 1 or any(x.get(k) is True for x in (data, g) for k in ("revision_conflict", "wrong_revision")):
        blocks.add("revision_conflict")
    return blocks


def _relation(links, sites, face, gerber_sha, errors):
    """Only a normalized, trusted component anchor, never a text glyph location."""
    if not links:
        return None
    if len(links) != 1:
        errors.add("ambiguous_labeled_relation")
        return None
    rel, = links
    if not (rel.get("kind") in ("silk", "x2_component") and rel.get("reliable") is True
            and rel.get("aligned") is True and rel.get("gerber_sha256") == gerber_sha
            and rel.get("side") == face and face in ("top", "bottom") and point(rel.get("xy_mm"))
            and label(rel.get("evidence_id")) and
            (rel["kind"] != "silk" or (sites and sorted(rel.get("site_ids", [])) ==
                                        sorted(s["id"] for s in sites)))):
        errors.add("unverified_labeled_relation")
        return None
    if rel["kind"] == "silk":
        # "xy_mm" is the independently established anchor, not the text location.
        # A reliable relation must still point to exactly one physical hypothesis.
        points = {tuple(p["xy"]) for p in sites}
        points.add(tuple(center([s["xy"] for s in sites])))
        if sum(dist(q, rel["xy_mm"]) <= POSITION for q in points) != 1:
            errors.add("silk_to_geometry_conflict_or_tie")
            return None
    return rel


def _prepare(data, rules, tables):
    geometry_error = None
    try:
        raw = physical_evidence(data.get("layers"))
        groups, defects = _physical(data["layers"], raw)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        # Keep the independent BOM lookup. Do not silently accept partial copper.
        geometry_error = "invalid_gerber_geometry:" + str(exc)
        raw = dict(drill_count=None, drill_counts={}, exclusion_counts={geometry_error:1})
        groups, defects = {}, {}
    sites, issues, links = defaultdict(list), defaultdict(set), defaultdict(list)
    for ref in sorted(set(groups) | set(defects)):
        k = rules.ref(ref)
        if sites[k] and groups[ref]:
            issues[k].add("multiple_x2_ref_aliases")
        sites[k].extend(groups[ref])
        issues[k].update(defects[ref])
    cluster_ids = defaultdict(set)
    for layer in ([] if geometry_error else data["layers"]):
        if layer["kind"] in SIDES:
            for flash in layer["flashes"]:
                if flash.get("component_ref") and flash.get("cluster_id") is not None:
                    cluster_ids[rules.ref(flash["component_ref"])].add(str(flash["cluster_id"]))
    for link in data.get("labeled_relations", []):
        links[rules.ref(link.get("ref"))].append(link)
    rows = data["rows"]
    counts = Counter(rules.ref(k) for k in rows)
    cp_rows = Counter(c.get("source_row") for r in rows.values() for c in r.get("cpl_records", []))
    if tables:
        require(all(set(t) <= set(counts) for t in tables.values()), "csv_reference_absent_from_union")
    prepared, votes = {}, []
    for ref, row in sorted(rows.items()):
        k = rules.ref(ref)
        duplicates = any(cp_rows[c.get("source_row")] != 1 for c in row.get("cpl_records", []))
        identity, cp, errors, excluded = _identity(ref, row, rules, tables, counts[k] != 1, duplicates)
        pts = sites[k]
        geo = set(issues[k])
        if geometry_error:
            geo.add(geometry_error)
        revisions = {str(v).strip() for v in (
            row.get("revision"), (row.get("bom") or {}).get("revision"), cp.get("revision"),
            data["geometry"].get("source_revision"), data["geometry"].get("declared_revision"),
            *(src.get("revision") for src in data["source_hashes"].values())) if v}
        if len(revisions) > 1:
            errors.add("revision_conflict")
        if len(cluster_ids[k]) > 1:
            geo.add("multiple_labeled_clusters")
        smd_faces = {p["side"] for p in pts if p["kind"] == "smd"}
        if len(smd_faces) > 1:
            geo.add("multiple_copper_faces")
        if len(pts) > MAX_SITES:
            geo.add("site_limit")
        if len({p["kind"] for p in pts}) > 1:
            geo.add("mixed_mount")
        if pts and min(Counter(p["pin"] for p in pts).values()) > 1:
            geo.add("repeated_full_label_set")
        if len({tuple(p["xy"]) for p in pts}) != len(pts):
            geo.add("duplicate_physical_site")
        if identity["cpl_present"]:
            if not cp or "cpl" not in data["source_hashes"]:
                errors.add("cpl_provenance_or_cardinality")
            if not point([cp.get("x_mm"), cp.get("y_mm")]) or not number(cp.get("rotation_raw")):
                geo.add("cpl_position_or_angle_missing")
            if cp.get("side") not in ("top", "bottom"):
                geo.add("invalid_cpl_face")
            if smd_faces and smd_faces != {cp.get("side")}:
                geo.add("cpl_face_conflict")
        face = cp.get("side") if cp else next(iter(smd_faces)) if len(smd_faces) == 1 else None
        if not face and not cp and len(links[k]) == 1:
            face = links[k][0].get("side")
        rel = _relation(links[k], pts, face, data["source_hashes"]["gerber"]["sha256"], geo)
        if not pts and not rel:
            geo.add("no_labeled_geometry")
        if face not in ("top", "bottom"):
            geo.add("mounting_face_unknown")
        if cp and not (errors or geo or excluded):
            if pts:
                vote = _vote(ref, cp, pts, {}, geo)
                if vote:
                    votes.append(vote)
            elif rel:
                # An explicit component origin is usable for translation only.
                votes.append(dict(ref=ref, src=(cp["x_mm"], cp["y_mm"]), mean=rel["xy_mm"],
                                  point_kind="component", anchor_pin=None, sites=[],
                                  options=[dict(xy=rel["xy_mm"], centroid=True, pin=None)]))
        prepared[ref] = dict(identity=identity, cp=cp, errors=errors, excluded=excluded,
                             sites=pts, geometry_issues=geo, face=face, relation=rel)
    return prepared, votes, dict(drills=raw["drill_count"], drill_counts=raw["drill_counts"],
                                 exclusions=raw["exclusion_counts"])


def _angle_error(a, b):
    return abs((a - b + 180) % 360 - 180)


def _frame(data, votes):
    g = data["geometry"]
    flags = _frame_inputs(data, True)
    if "cpl" not in data["source_hashes"]:
        flags.add("no_cpl_source")
    size = g.get("dimensions_mm")
    extent = "normalized_outline"
    if not point(size) or min(size) <= 0:
        # A spread test only, never an outline or a board size assertion.
        box = bounds([v["src"] for v in votes]) if votes else [0]*4
        size = [box[i+2]-box[i] for i in range(2)]
        extent = "cpl_anchor_extent_only"
    try:
        result, t, residuals = _solve(votes, size)
    except ValueError as e:
        result, t, residuals = dict(eligible=len(votes), numeric_consensus_passed=False,
                                    blockers=[str(e)]), None, {}
    declared = g.get("upstream_frame_asserted")
    # The upstream bridge asserts its exact canonical coordinate enum, not a
    # free-form pose. Interpret identity only under explicit source scope and
    # revision; still independently solve and compare rigid consensus below.
    if (declared == "TOP_VIEW_XY_CCW_DEG"
            and g.get("upstream_scope_confirmed") is True
            and g.get("same_revision_asserted") is True):
        declared = dict(mirror_y=False, rotation_deg=0.0, translation_mm=[0.0,0.0])
    if declared and t:
        actual = _transform(t)
        if (not isinstance(declared, dict) or declared.get("mirror_y") is not actual["mirror_y"]
                or not number(declared.get("rotation_deg")) or
                _angle_error(declared["rotation_deg"], actual["rotation_deg"]) > .01 or
                not point(declared.get("translation_mm")) or
                dist(declared["translation_mm"], t[3:]) > POSITION):
            flags.add("upstream_frame_conflict")
    result["blockers"] = sorted(flags | set(result["blockers"]))
    result["spread_basis"] = extent
    result["accepted_transform"] = _transform(t) if t and not result["blockers"] else None
    result["scope_confirmed"] = g.get("upstream_scope_confirmed") is True
    result["same_revision_asserted"] = g.get("same_revision_asserted") is True
    return result, t if result["accepted_transform"] else None, residuals


# Rigid, label-preserving SMT centre registration from sop_smt_candidate_audit.
# Also used on the joined physical hole IDs, with both faces checked below.
def center_pattern(local,actual,side,tol=JOIN):
    """Rigid pin-labelled complete nominal centre correspondence. A duplicate
    logical label is allowed only at distinct physical sites; ambiguity gated."""
    if not (JOIN<=tol<=.1):raise ValueError("invalid comparison tolerance")
    if side not in ("top","bottom") or not local or len(local)!=len(actual) or len(local)>MAX_SITES:return []
    if Counter(p["pin"] for p in local)!=Counter(p["pin"] for p in actual):return []
    if len({tuple(p["xy"]) for p in actual})!=len(actual):return []
    base=[(p["xy"][0],-p["xy"][1] if side=="top" else p["xy"][1]) for p in local]
    if len(base)==1:return [] # single-point geometry cannot determine orientation
    i,j=max(((i,j) for i in range(len(base)) for j in range(i)),key=lambda p:dist(base[p[0]],base[p[1]]))
    dx=base[j][0]-base[i][0];dy=base[j][1]-base[i][1]
    L=hypot(dx,dy)
    if L<=JOIN:return []
    if sum(p["pin"]==local[i]["pin"] for p in actual)*sum(p["pin"]==local[j]["pin"] for p in actual)>256:
        return []
    solutions={}
    for p in [a for a in actual if a["pin"]==local[i]["pin"]]:
        for q in [a for a in actual if a["pin"]==local[j]["pin"]]:
            vx=q["xy"][0]-p["xy"][0];vy=q["xy"][1]-p["xy"][1]
            if abs(hypot(vx,vy)-L)>2*tol:continue
            t=atan2(vy,vx)-atan2(dy,dx);ca,si=cos(t),sin(t)
            rotate=lambda x,y:(ca*x-si*y,si*x+ca*y)
            r=rotate(*base[i]);shift=(p["xy"][0]-r[0],p["xy"][1]-r[1])
            pairs=[];used=set()
            for a,xy in zip(local,base):
                v=rotate(*xy);pos=(v[0]+shift[0],v[1]+shift[1])
                matches=[(n,b) for n,b in enumerate(actual) if b["pin"]==a["pin"] and dist(b["xy"],pos)<=tol]
                if len(matches)!=1 or matches[0][0] in used:break
                n,b=matches[0];used.add(n)
                # Gerber macro extents are not the original roundrect/size.
                # Do not invent pad outline equality.
                shape={"rect":"R","circle":"C","oval":"O"}.get(a["shape"])
                pairs.append(dict(pin=a["pin"],physical_id=b["id"],actual_xy_mm=b["xy"],
                                  expected_xy_mm=pos,center_delta_mm=dist(pos,b["xy"]),
                                  official_shape=a["shape"],gerber_shape=b["shape"],
                                  shape_label_agrees=(shape==b["shape"]) if shape and b["shape"]!="MACRO" else None))
            if len(pairs)<len(local):continue
            angle=degrees(t)%360;key=(round(angle,6)%360,*(round(v,6) for v in shift))
            solutions[key]=dict(angle_candidate_deg=angle,origin_candidate_mm=shift,
                   max_center_delta_mm=max(p["center_delta_mm"] for p in pairs),
                   physical_map=pairs,full_copper_outline_verified=False,
                   shape_labels_known=sum(p["shape_label_agrees"] is not None for p in pairs),
                   shape_label_mismatches=sum(p["shape_label_agrees"] is False for p in pairs))
    return sorted(solutions.values(),key=lambda s:(s["max_center_delta_mm"],s["angle_candidate_deg"]))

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
                basis="candidate only: zero-offset STEP convention, physical fit pending",
                cpl_side_convention_verified=False, cpl_angle_verified=False,
                cpl_origin_verified=False, actual_placement_verified=False)



def compare_body(target, candidate):
    """L/W/H in the same physical axes. A missing axis is never replaced by a land/pad extent."""
    require(len(target) == len(candidate) == 3, "three_body_axes_required")
    ratios, issues = [], []
    for axis, x, y in zip("XYZ", target, candidate):
        for value in (x, y):
            require(value is None or number(value) and value > 0, "invalid_body_dimension")
        if x is None or y is None:
            ratios.append(None)
            if axis != "Z" or x is not None:
                issues.append(axis + "_comparison_missing")
        else:
            r = min(x,y) / max(x,y)
            ratios.append(r)
            if r < .70:
                issues.append(axis + "_below_0.70")
    return dict(target_mm=target, candidate_mm=candidate, min_over_max=ratios,
                height="NOT VERIFIED" if ratios[2] is None else "COMPARED",
                blockers=issues, similar_eligible=not issues)


def _distances(pads):
    return sorted(dist(a["xy"], b["xy"]) for a,b in itertools.combinations(pads, 2))


def _shape_checks(pads, actual, fit, issues):
    # Adapted from auto_frame.compare_pattern, checking each physical copper
    # face. Aperture MACRO extents cannot certify a KiCad rounded rectangle.
    by_id = {p["id"]:p for p in actual}
    angle = fit["angle_candidate_deg"]
    for pad, pair in zip(pads, fit["physical_map"]):
        site = by_id[pair["physical_id"]]
        if pad.get("drill") is not None and abs(pad["drill"] - site["drill"]) > JOIN:
            issues.add("drill_diameter_conflict")
        for copper in site.get("copper", [site]):
            if dist(copper["xy"], pair["expected_xy_mm"]) > JOIN:
                issues.add("copper_center_conflict")
            expected = {"rect":"R", "circle":"C", "oval":"O"}.get(pad["shape"])
            if expected is None or copper["shape"] == "MACRO":
                issues.add("pad_outline_not_verified")
                continue
            if expected != copper["shape"]:
                issues.add("pad_shape_conflict")
            rot = angle + (1 if site["side"] != "bottom" else -1) * pad["rotation"]
            if expected != "C" and abs((rot+45) % 90-45) > .0001:
                issues.add("off_axis_aperture_unverified")
                continue
            size = pad["size"][::-1] if round(rot/90) % 2 else pad["size"]
            if any(abs(a-b) > JOIN for a,b in zip(size, copper["size"])):
                issues.add("pad_size_conflict")


def compare_pattern(pads, sites, side, pad_issue=None):
    issues = set()
    out = dict(local_sites=len(pads), physical_sites=len(sites), rigid_solutions=0,
               pattern_verified=False, pin1_xy_mm=None, angle_deg=None, origin_mm=None)
    if pad_issue:
        issues.add(pad_issue)
    if side not in ("top", "bottom"):
        issues.add("unknown_face")
    if not sites or not pads:
        issues.add("missing_pad_evidence")
    elif len(sites) != len(pads) or len(sites) > MAX_SITES:
        issues.add("physical_site_count_conflict")
    elif len(pads) == 1:
        issues.add("single_point_orientation_unknown")
    elif {p["kind"] for p in pads + sites} not in ({"smd"}, {"thru_hole"}):
        issues.add("mount_type_conflict")
    elif any(p.get("side") and p["side"] != side for p in sites):
        issues.add("mount_face_conflict")
    if not issues:
        a, b = _distances(pads), _distances(sites)
        delta = max(abs(x-y) for x,y in zip(a,b))
        out.update(max_pair_distance_delta_mm=round(delta, 8), nearest_pitch_mm=[a[0], b[0]])
        if delta > 2*JOIN:
            issues.add("pitch_or_layout_conflict")
        if Counter(p["pin"] for p in pads) != Counter(p["pin"] for p in sites):
            issues.add("pin_label_or_multiplicity_conflict")
        fits = center_pattern(pads, sites, side) if not issues else []
        out["rigid_solutions"] = len(fits)
        if len(fits) == 1:
            fit, = fits
            _shape_checks(pads, sites, fit, issues)
            by_one = [p for p in sites if p["pin"] == "1"]
            out.update(origin_mm=_round_xy(fit["origin_candidate_mm"]),
                       angle_deg=round(fit["angle_candidate_deg"], 8) % 360,
                       max_center_delta_mm=round(fit["max_center_delta_mm"], 9),
                       pin1_xy_mm=by_one[0]["xy"] if len(by_one) == 1 else None,
                       site_map=[[p["pin"], p["physical_id"]] for p in fit["physical_map"]],
                       pattern_verified=not issues)
        elif not issues:
            issues.add("ambiguous_rigid_pose" if fits else "no_rigid_label_mapping")
    out["blockers"] = sorted(issues)
    return out


# The shorthand is *not* exact identity. A class, package token, distinct
# two-pin SMD evidence and pitch band all have to agree for a nominal search.
CHIP_BANDS = {"0402": (.72, 1.25), "0603": (1.30, 1.94), "0805": (1.72, 2.48),
              "1206": (2.45, 3.66), "1008": (2.05, 3.15)}
BASE = {"EXACT_MPN": 500, "DECLARED_FOOTPRINT": 400, "EXACT_STANDARD": 350,
        "NOMINAL_STANDARD": 250, "SIMILAR_STATIC": 150, "LAYOUT_LEAD": 50}


def _chip(identity, pts):
    token = identity["package_key"].split(":")[-1]
    code = re.fullmatch(r"(?i)(C|R|LED)?[ _-]?(\d{4})(?:-R-RD)?", token)
    if not code or code[2] not in CHIP_BANDS or not _two_pad(pts):
        return None
    prefix = re.fullmatch(r"([a-z]+)\d+", identity["ref_key"])
    kind = {"c":"C", "r":"R", "led":"LED", "f":"Fuse", "l":"L"}.get(prefix[1] if prefix else "")
    value = _token(identity["value"])
    if prefix and prefix[1] == "d" and value == "led":
        kind = "LED"
    if not kind or (code[1] and kind.lower() != code[1].lower()):
        return None
    if kind in ("C", "R", "L") and not re.match(r"^(?:\d|\.\d)", value):
        return None
    if not (value or _present(identity["sku"]) or _present(identity["mpn"])):
        return None
    lo, hi = CHIP_BANDS[code[2]]
    return (kind, code[2]) if lo <= dist(pts[0]["xy"], pts[1]["xy"]) <= hi else None


def _two_pad(pts):
    return (len(pts) == 2 and {p["kind"] for p in pts} == {"smd"} and
            {p["pin"] for p in pts} == {"1","2"} and len({p["side"] for p in pts}) == 1)


def _generate(row, library, rules):
    identity, pts = row["identity"], row["sites"]
    key, issues, proposals = identity["package_key"], set(), []
    names = library.names.get(key, [])
    raw_keys = [_name(identity[k]) for k in ("footprint", "cpl_footprint")]
    if len(names) > 1 or (not any(":" in raw for raw in raw_keys) and any(
            len(library.names.get(raw, [])) > 1 for raw in raw_keys)):
        issues.add("ambiguous_library_name")
    for name in names:
        tier = "DECLARED_FOOTPRINT" if ":" in key else "EXACT_STANDARD"
        proposals.append((name, tier, "qualified_name" if ":" in key else "bare_catalog_name", None, None))
    maker = rules.maker(identity["manufacturer"])
    for link in rules.mpns:
        if (maker and _present(identity["mpn"]) and maker == rules.maker(link["manufacturer"])
                and _token(identity["mpn"]) == _token(link["mpn"])):
            proposals.append((link["footprint"], "EXACT_MPN", link["evidence"], link["sha256"], None))
            if names and link["footprint"] not in names:
                issues.add("mpn_package_link_conflict")
    for link in rules.alternatives:
        if key == _name(link["package"]):
            body = compare_body(link["target_mm"], link["candidate_mm"])
            body["evidence"] = link["body_evidence"]
            proposals.append((link["footprint"], "SIMILAR_STATIC", link["evidence"], link["sha256"], body))
    # Missing placement metadata cannot erase a sound physical retrieval hint.
    site_issues = row["geometry_issues"] - {"mounting_face_unknown", "cpl_position_or_angle_missing",
                                             "invalid_cpl_face", "cpl_face_conflict"}
    if not names and not site_issues:
        chip = _chip(identity, pts)
        if chip:
            for name in library.chips.get(chip, []):
                proposals.append((name, "NOMINAL_STANDARD", "package_class_value_x2_pitch", None, None))
        # Exact, enumerated standard spellings only. Never strip a vendor library qualifier.
        short = {"sod-123":"D_SOD-123", "sod-323":"D_SOD-323", "sot-323":"SOT-323_SC-70",
                 "sot-583":"SOT-583-8", "sot-563-6":"SOT-563"}.get(key)
        standard = re.fullmatch(r"sot[ _-]?(23)(?:[ _-]([3568]))?", key)
        if standard:
            short = "SOT-23" + ("-" + standard[2] if standard[2] else "")
        if short and pts:
            if len(library.names.get(_name(short), [])) > 1:
                issues.add("ambiguous_library_name")
            for name in library.names.get(_name(short), []):
                proposals.append((name, "NOMINAL_STANDARD", "standard_nomenclature_with_x2", None, None))
        # BD is a stated circular diameter. L/W/LS are NOT used as body height.
        can = re.fullmatch(r"cap-smd_bd(\d+(?:\.\d+)?)-l[\d.]+-w[\d.]+-fd-ls[\d.]+", key.split(":")[-1])
        if (can and _two_pad(pts) and re.fullmatch(r"c\d+", identity["ref_key"]) and
                re.search(r"(?i)\d\s*[µunmp]?f\b", identity.get("value") or "")):
            diameter = float(can[1])
            for name in library.cans:
                hint = float(name.split("CP_Elec_")[1].split("x")[0])
                if hint != diameter or diameter <= 0:
                    continue
                info, _ = library.probe(name)
                spec = re.search(r"(?i)electrolytic,.*?(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm\b",
                                 info["description"])
                body = None
                if spec and float(spec[1]) == hint:
                    body = compare_body([diameter, diameter, None], [hint, hint, float(spec[2])])
                    body["evidence"] = "explicit_BD_and_pinned_electrolytic_descr_DxH"
                proposals.append((name, "SIMILAR_STATIC", "body_diameter_two_terminal", None, body))
    # Sparse mechanical leads only. Pitch does not tell a header from a socket,
    # prove body dimensions or select a mounting direction.
    if (not site_issues and 2 <= len(pts) <= MAX_SITES and
            all(p["kind"] == "thru_hole" for p in pts)):
        pitch = min(_distances(pts))
        for expected, name in library.grids.get(len(pts), []):
            if abs(expected-pitch) <= .01 and name not in names:
                proposals.append((name, "LAYOUT_LEAD", "hole_count_and_pitch_only", None, None))
    return proposals, issues


def _score(tier, pattern, body):
    scores = dict(identity=BASE[tier], pattern=0, dimensions=0)
    if pattern["pattern_verified"]:
        scores["pattern"] = 30
    elif pattern["rigid_solutions"] == 1:
        scores["pattern"] = 15
    elif "pitch_or_layout_conflict" in pattern["blockers"]:
        # Prefer a closer engineering lead without changing the hard fit gate.
        scores["pattern"] = -round(5 + min(20, 10*pattern["max_pair_distance_delta_mm"]), 4)
    if body and body["similar_eligible"]:
        scores["dimensions"] = round(10*min(r for r in body["min_over_max"] if r is not None), 3)
    return scores


def _rank(row, library, rules):
    proposals, issues = _generate(row, library, rules)
    groups, reviewed = defaultdict(list), []
    for name, tier, why, expected, body in proposals:
        info, assets = library.probe(name)
        pattern = compare_pattern(info["pads"], row["sites"], row["face"], info["pad_issue"])
        for asset in assets:
            pin = asset.get("source_sha256")
            reason = asset.get("reason")
            if expected and pin != expected:
                if not reason:
                    reason = "trusted_source_hash_mismatch"
                issues.add("trusted_source_hash_mismatch")
            if tier == "SIMILAR_STATIC" and (not body or not body["similar_eligible"]):
                reason = reason or ("body_dimensions_unverified" if not body else ",".join(body["blockers"]))
            evidence = dict(asset, tier=tier, basis=why, identity_score=BASE[tier])
            if body:
                evidence["body"] = body
            if reason:
                if info["pads"]:
                    evidence["footprint_pattern_only"] = pattern
                evidence.update(reason=reason, status="REJECTED" if asset["step_bytes_checked"] else "NOT AVAILABLE")
                reviewed.append(evidence)
                continue
            scores = _score(tier, pattern, body)
            evidence.update(pattern=pattern, score=sum(scores.values()), score_parts=scores)
            groups[pin].append(evidence)
    order = lambda e: (-e["score"], e["footprint"], e["path"])
    ranked = []
    for entries in groups.values():
        top, *others = sorted(entries, key=order)
        ranked.append(dict(top, other_bindings=others))
    ranked.sort(key=order)
    rank = 0
    for i, entry in enumerate(ranked):
        if not i or entry["score"] != ranked[i-1]["score"]:
            rank = i+1
        entry["rank"] = rank
    candidates = [e for e in ranked if e["tier"] != "LAYOUT_LEAD"]
    best = candidates[0] if candidates else None
    if best:
        if len(candidates) > 1 and best["score"] == candidates[1]["score"]:
            issues.add("equal_rank_models")
        if any(e["score"] == best["score"] and e["footprint"] != best["footprint"]
               for e in best["other_bindings"]):
            issues.add("equal_rank_footprints_same_model")
        if any(BASE[e["tier"]] >= BASE[best["tier"]] and e["status"] == "NOT AVAILABLE"
               for e in reviewed):
            issues.add("unavailable_peer_or_higher_identity")
    elif not proposals:
        issues.add("no_supported_identity_or_mechanics")
    elif ranked:
        issues.add("layout_only_body_or_identity_unknown")
    else:
        issues.add("no_usable_local_asset")
    return ranked, reviewed, issues, best


def _position(data, row, frame, transform, observation, best):
    """Numerical observation is distinct from a releasable nominal reference."""
    cp, pts, rel = row["cp"], row["sites"], row["relation"]
    flags = (row["geometry_issues"] | row["errors"] | row["excluded"] |
             _frame_inputs(data, row["identity"]["cpl_present"]))
    xy_mm, method = None, None
    if not flags and cp:
        if transform is None:
            flags.add("unique_cpl_frame_required")
        else:
            mapped = _apply(transform, (cp["x_mm"], cp["y_mm"]))
            if rel and dist(mapped, rel["xy_mm"]) > POSITION:
                flags.add("cpl_labeled_anchor_conflict")
            elif rel and pts and cp.get("point_kind", "unknown") != "unknown" and not (
                    observation and observation["vote"]):
                flags.add("declared_cpl_point_conflict")
            elif rel:
                xy_mm, method = mapped, "CPL+" + rel["kind"]
            elif observation and observation["vote"]:
                xy_mm = mapped
                method = "CPL+X2_" + observation["hypothesis"]
            elif (observation and (len(observation["coincident_pad_labels"]) +
                                   int(observation["centroid_distance_mm"] <= POSITION)) > 1):
                flags.add("ambiguous_cpl_anchor")
            elif (best and best["tier"] in ("DECLARED_FOOTPRINT", "EXACT_STANDARD", "EXACT_MPN")
                  and best["pattern"]["origin_mm"] and cp.get("point_kind", "unknown") == "unknown"
                  and dist(mapped, best["pattern"]["origin_mm"]) <= POSITION):
                xy_mm, method = mapped, "CPL+X2_rigid_origin"
            else:
                flags.add("cpl_not_corroborated_by_labeled_geometry")
    elif not flags and not row["identity"]["cpl_present"]:
        if rel:
            xy_mm, method = rel["xy_mm"], "GERBER_" + rel["kind"]
        elif pts and all(s["side"] == row["face"] for s in pts):
            xy_mm, method = center([p["xy"] for p in pts]), "X2_same_face_site_mean"
        else:
            flags.add("no_unique_same_face_reference")
    if not frame["scope_confirmed"]:
        flags.add("single_scope_not_attested")
    if not frame["same_revision_asserted"]:
        flags.add("same_revision_not_attested")
    if xy_mm is None:
        flags.add("position_unresolved")
    if xy_mm is not None:
        xy_mm = _round_xy(xy_mm)
    state = "NOMINAL" if not flags else "NUMERIC_ONLY" if xy_mm is not None else "BLOCKED"
    return dict(status=state, observed_mm=xy_mm, nominal_xy_mm=xy_mm if not flags else None,
                method=method, side=row["face"], blockers=sorted(flags),
                cpl_xy_mm=[cp.get("x_mm"), cp.get("y_mm")] if cp else None,
                cpl_rotation_raw=cp.get("rotation_raw"), observation=observation,
                relation_id=rel.get("evidence_id") if rel else None,
                site_ids=[s["id"] for s in pts], pin_labels=[s["pin"] for s in pts],
                drill_ids=[s["id"] for s in pts if s["kind"] == "thru_hole"])


def _pose(row, position, frame, best, lookup_issues, proof, sources):
    flags = set(position["blockers"]) | set(lookup_issues)
    cp = row["cp"]
    out = dict(status="BLOCKED", rigid_pose=None, angle_delta_deg=None,
               origin_delta_mm=None, pin1_xy_mm=None, height="NOT VERIFIED")
    if not cp:
        flags.add("no_independent_cpl_orientation")
    if not best:
        flags.add("no_static_candidate")
    else:
        pattern = best["pattern"]
        out.update(pin1_xy_mm=pattern["pin1_xy_mm"], angle_candidate_deg=pattern["angle_deg"],
                   origin_candidate_mm=pattern["origin_mm"], model_sha256=best["source_sha256"],
                   height=best.get("body", {}).get("height", "NOT VERIFIED"))
        flags.update(pattern["blockers"])
        if best["tier"] in ("NOMINAL_STANDARD", "SIMILAR_STATIC"):
            flags.add("engineering_alternative_only")
        if not pattern["pin1_xy_mm"]:
            flags.add("unique_pin1_not_verified")
        if pattern["origin_mm"] and position["observed_mm"]:
            d = dist(pattern["origin_mm"], position["observed_mm"])
            out["origin_delta_mm"] = round(d, 8)
            if d > JOIN:
                flags.add("cpl_origin_conflict")
        else:
            flags.add("origin_agreement_unverified")
        sign = 1 if row["face"] == "top" else -1
        attested = (label(proof.get("evidence_id")) and
                    proof.get("board_sources") == {k:v["sha256"] for k,v in sources.items()} and
                    proof.get("source_sha256") == best["source_sha256"] and
                    proof.get("side") == row["face"] and
                    proof.get("insertion_axis_board") == [0, 0, -sign] and
                    proof.get("pin1_verified") is True and
                    proof.get("angle_convention") in ("ccw_source_xy", "cw_source_xy") and
                    proof.get("origin_convention") == "footprint_origin" and
                    proof.get("side_convention_verified") is True)
        if not attested:
            flags.add("face_direction_pin1_or_conventions_not_attested")
        t = frame["accepted_transform"]
        if cp and t and number(cp.get("rotation_raw")) and pattern["angle_deg"] is not None:
            # Compare both signs for diagnosis. Never pick the smaller error as a convention.
            signed = (-1 if t["mirror_y"] else 1)*cp["rotation_raw"]
            ccw = _angle_error(t["rotation_deg"]+signed, pattern["angle_deg"])
            cw = _angle_error(t["rotation_deg"]-signed, pattern["angle_deg"])
            convention = proof["angle_convention"] if attested else "unverified_ccw_hypothesis"
            delta = cw if convention == "cw_source_xy" else ccw
            out.update(angle_delta_deg=round(delta, 8), cw_delta_deg=round(cw, 8),
                       ccw_delta_deg=round(ccw, 8), angle_convention=convention)
            if delta > .5:
                flags.add("cpl_angle_convention_ambiguous" if not attested and cw <= .5
                          else "cpl_rotation_conflict")
        else:
            flags.add("angle_agreement_unverified")
        if not number(proof.get("thickness_mm")) or proof["thickness_mm"] <= 0:
            flags.add("board_thickness_unverified")
        if not flags:
            pose = rigid_pose(row["face"], pattern["angle_deg"], pattern["origin_mm"], proof["thickness_mm"])
            pose.update(cpl_side_convention_verified=True, cpl_angle_verified=True, cpl_origin_verified=True)
            out.update(status="STATIC_REVIEW_ONLY", rigid_pose=pose, evidence_id=proof["evidence_id"])
    out["blockers"] = sorted(flags)
    return out


def _result(data, ref, row, frame, transform, observation, library, rules):
    identity = row["identity"]
    excluded = row["excluded"]
    eligible = not excluded
    ranked, reviewed, lookup_issues, best = [], [], set(row["errors"]), None
    if eligible and not lookup_issues:
        ranked, reviewed, lookup_issues, best = _rank(row, library, rules)
    if not eligible:
        category = "EXCLUDED"
    elif row["errors"]:
        category = "SOURCE_CONFLICT"
    elif "ambiguous_library_name" in lookup_issues or "mpn_package_link_conflict" in lookup_issues:
        category = "AMBIGUOUS"
    elif best:
        category = best["tier"]
    elif any(r["status"] == "NOT AVAILABLE" and r["tier"] != "LAYOUT_LEAD" for r in reviewed):
        category = "NOT AVAILABLE"
    else:
        category = "UNRESOLVED"
    mpn_status = "ABSENT" if not _present(identity["mpn"]) else "NO_TRUSTED_LINK"
    if mpn_status != "ABSENT" and not _present(identity["manufacturer"]):
        mpn_status = "MANUFACTURER_ABSENT"
    if any(r["tier"] == "EXACT_MPN" for r in reviewed):
        mpn_status = "TRUSTED_LINK_NOT_AVAILABLE"
    if best and best["tier"] == "EXACT_MPN":
        mpn_status = "TRUSTED_LINK" if not lookup_issues else "CONFLICT_OR_TIE"
    position = _position(data, row, frame, transform, observation, best if not lookup_issues else None)
    proof = data["rows"][ref].get("pose_evidence") or {}
    pose = _pose(row, position, frame, best, lookup_issues, proof, data["source_hashes"])
    return dict(identity=identity, denominator_eligible=eligible, excluded=sorted(excluded),
                mpn_status=mpn_status, lookup=category, lookup_blockers=sorted(lookup_issues),
                ranked=ranked, unavailable_or_rejected=reviewed, position=position, pose=pose,
                physical_fit=dict(status="NOT VERIFIED", reason="separate_physical_binding_required"),
                **DENIED)


def summarize(rows):
    eligible = [r for r in rows.values() if r["denominator_eligible"]]
    levels = Counter(r["lookup"] for r in eligible)
    reason = lambda key: dict(Counter(x for r in eligible for x in r[key]["blockers"]))
    candidates = [r for r in eligible if r["lookup"] in BASE and r["lookup"] != "LAYOUT_LEAD"]
    return dict(union=len(rows), bom_backed=sum(bool(r["identity"]["bom_rows"]) for r in rows.values()),
                eligible=len(eligible), excluded=len(rows)-len(eligible),
                exclusion_reasons_nonexclusive=dict(Counter(x for r in rows.values() for x in r["excluded"])),
                fitted_confirmed=sum(r["identity"]["fitted"] is True for r in eligible),
                fitted_unknown=sum(r["identity"]["fitted"] is None for r in eligible),
                cpl_present=sum(r["identity"]["cpl_present"] for r in eligible),
                mpn=dict(Counter(r["mpn_status"] for r in eligible)), lookup=dict(levels),
                refs_with_local_static_candidates=len(candidates),
                refs_with_unique_rank_and_binding=sum(not r["lookup_blockers"] for r in candidates),
                refs_with_equal_rank_models=sum("equal_rank_models" in r["lookup_blockers"] for r in candidates),
                refs_with_layout_leads_only=sum(bool(r["ranked"]) and r["ranked"][0]["tier"] == "LAYOUT_LEAD"
                                                for r in eligible),
                refs_with_rigid_centers=sum(any(c["pattern"]["rigid_solutions"] == 1 for c in r["ranked"]
                                               if c["rank"] == 1) for r in candidates),
                refs_with_full_pad_pattern=sum(any(c["pattern"]["pattern_verified"] for c in r["ranked"]
                                                   if c["rank"] == 1) for r in candidates),
                positions=dict(Counter(r["position"]["status"] for r in eligible)),
                pose_review_only=sum(r["pose"]["status"] == "STATIC_REVIEW_ONLY" for r in eligible),
                lookup_blockers=dict(Counter(x for r in eligible for x in r["lookup_blockers"])),
                position_blockers=reason("position"), pose_blockers=reason("pose"),
                physical_fit_verified_count=0, rendered_count=0, approved_count=0, animation_count=0)


def analyze(data, library, *, source_root, expected_digest, rules=None, check_csv=False):
    """Revalidate normalized input AND the original source files, before any matching.

    expected_digest must come from the trusted normalizer. An external caller
    must never mint it from a submitted, untrusted document. Fail closed on
    integrity failure. Use check_csv for the isolated public CSV dialects only.
    """
    require(valid_sha(expected_digest) and digest(data) == expected_digest, "normalized_digest_mismatch")
    require(isinstance(data["rows"], dict) and 0 < len(data["rows"]) <= 5000, "reference_count")
    rules = rules or Rules()
    blobs = _verify_sources(data, source_root)
    tables = _tables(blobs, rules) if check_csv else {}
    board, votes, physical = _prepare(data, rules, tables)
    frame, t, observations = _frame(data, votes)
    library.reset()
    rows = {ref:_result(data, ref, row, frame, t, observations.get(ref), library, rules)
            for ref, row in board.items()}
    return dict(schema="pcba-sop/universal-static-match/1", normalized_digest=expected_digest,
                sources=data["source_hashes"], source_bytes_verified=True, raw_csv_joined=check_csv,
                product_sha256=data["geometry"].get("upstream_product_sha256"),
                index_sha256=library.pin, rules_authority=rules.authority, rules_sha256=digest(vars(rules)),
                source_scope=data.get("source_scope"), cad_supplement_used=False,
                gerber_scope=data.get("gerber_scope"), cpl_scope=data.get("cpl_scope"),
                numeric_frame=frame, physical_evidence=physical, counts=summarize(rows), rows=rows,
                library_access=dict(footprints_requested=len(library.cache), checked_step_files=len(library.assets),
                                    license_error=library.issue), **DENIED)


def public_library():
    subset = _local(ROOT, "public-model-subset")
    return Library(_local(ROOT, "public-evidence/full-index.json"), INDEX_PIN,
                   _local(subset, "footprints"), _local(subset, "3dmodels"))


def public_report():
    library = public_library()
    idx = library.index
    provenance = {k:idx.get(k) for k in ("version", "counts", "complete", "model_source",
                  "model_archive_sha256", "model_license", "model_license_sha256", "footprint_commit",
                  "footprint_inventory_sha256", "model_inventory_sha256", "step_package_complete")}
    provenance.update(index_sha256=library.pin, footprint_license_sha256=LICENSE_PIN,
                      footprint_files_present=sum(1 for _ in library.footprints.rglob("*.kicad_mod")),
                      step_files_present=sum(1 for _ in library.models.rglob("*.step")))
    boards = {}
    for name, pin in PUBLIC_PINS.items():
        root = _local(ROOT, "public-inputs/" + name)
        data = _json(checked(root, "normalized-current.json", pin))
        item = analyze(data, library, source_root=root, expected_digest=digest(data), check_csv=True)
        item["normalized_file_sha256"] = pin
        boards[name] = item
    return dict(schema="pcba-sop/public-universal-static-match/1", library=provenance, boards=boards,
                scope="Offline source-backed lookup only. Layout leads excluded from model coverage.",
                denominator="BOM-backed identifiable components excluding DNP, non-fitted and board features. Unknown fit retained separately.",
                policy=dict(body_min_over_max=.7, pin_tolerance_mm=JOIN, position_tolerance_mm=POSITION,
                            scale_applied=False,
                            animation_gate="explicit_engineer_opt_in_AND_independent_physical_gate"), **DENIED)


def write_report(report):
    target = _local(ROOT, "public-model-match-report.json")
    require(not target.exists() or target.stat().st_nlink == 1, "unsafe_report_target")
    target.write_bytes(canonical(report) + b"\n")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true", help="write the public JSON report here")
    args = parser.parse_args()
    report = public_report()
    if args.report:
        write_report(report)
    for name, board in report["boards"].items():
        counts = board["counts"]
        print(name, counts["eligible"], "/", counts["union"], counts["lookup"], counts["positions"])
