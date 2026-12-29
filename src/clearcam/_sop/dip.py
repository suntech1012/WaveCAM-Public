import re, math
from . import sop_gerber_anchors as anchors, sop_universal_model_match as auto
from .sop_gerber_anchors import JOIN, number, point, require
from .sop_model_registry import digest, MIN_RADIAL_SHRINK as SHRINK
from .binding import _only, _transform, rigid_pose
from .. import direct_occ as occ
from ..direct_occ import below_seat, bounds, horizontal, placed, solid_volume
EPS = 1e-6
VOLUME_EPS = 1e-8
def _check_slot(line, width, drills):
    """A G85 slot cannot supply a round hole or intersect an attributed bore."""
    xy = r"X(-?\d+\.\d+)Y(-?\d+\.\d+)"
    slot = re.fullmatch(xy + "G85" + xy, line)
    require(slot and number(width) and width > 0, "invalid drill slot")
    x, y, u, v = map(float, slot.groups())
    dx, dy = u-x, v-y
    length2 = dx*dx + dy*dy
    require(length2 > 0, "degenerate drill slot")
    for h in drills:
        if h.get("ref"):
            a, b = h["drill_xy_mm"]
            t = min(1, max(0, ((a-x)*dx+(b-y)*dy)/length2))
            distance = math.hypot(a-(x+t*dx), b-(y+t*dy))
            require(distance > (width+h["diameter_mm"])/2 + EPS, "slot overlaps attributed bore")

def _round_drills(raw, physical):
    """Cross-check normalized drill ordinals directly against the KiCad Excellon subset."""
    lines = raw.decode("ascii").splitlines()
    require(lines[0] == "M48" and lines[-1] == "M30" and lines.count("METRIC") == 1
            and lines.count("G90") == 1 and "G91" not in lines, "unsupported drill mode")
    tools, records = {}, {}
    tool = None
    slots = 0
    for i, line in enumerate(lines):
        definition = re.fullmatch(r"(T\d+)C(\d+\.\d+)", line)
        if definition:
            key, diameter = definition.groups()
            func = re.fullmatch(r"; #@! TA.AperFunction,(Plated,PTH|NonPlated,NPTH),"
                                r"(ComponentDrill|ViaDrill)", lines[i-1])
            require(func and key not in tools, "unknown drill plating or repeated tool")
            tools[key] = (float(diameter), func[1] == "Plated,PTH", func[2])
        elif re.fullmatch(r"T\d+", line):
            require(line in tools, "undefined drill tool")
            tool = line
        elif line.startswith("X"):
            if "G85" in line:
                require(tool in tools, "missing slot tool")
                _check_slot(line, tools[tool][0], physical["drills"])
                slots += 1
                continue
            hit = re.fullmatch(r"X(-?\d+\.\d+)Y(-?\d+\.\d+)", line)
            require(hit and tool and len(records) < len(physical["drills"]), "unsupported drill hit")
            h = physical["drills"][len(records)]
            diameter, plated, kind = tools[tool]
            require(math.dist(h["drill_xy_mm"], tuple(map(float, hit.groups()))) <= EPS
                    and h["diameter_mm"] == diameter and h["plated"] is plated,
                    "raw drill position, diameter or plating mismatch")
            records[h["physical_id"]] = dict(tool=tool, line=i+1, function=kind, plated=plated)
        elif line and not line.startswith(";"):
            require(line in ("M48", "FMAT,2", "METRIC", "%", "G90", "G05", "M30"),
                    "unsupported drill command")
    require(len(records) == physical["drill_count"], "drill coverage mismatch")
    return records, slots

def _x2_flashes(raw, ref):
    """Read explicit pin-tagged, absolute D03 records for a selected connector only."""
    lines = raw.decode("utf-8").splitlines()
    fmt = _only((m for line in lines if (m := re.fullmatch(r"%FSLAX4([56])Y4\1\*%", line))),
                "unknown X2 format")
    scale = 10**int(fmt[1])
    result = {}
    for i, line in enumerate(lines):
        if not line.startswith("%TO.P," + ref + ","):
            continue
        pin = line.split(",")[2].split("*")[0]
        j = i+1
        if lines[j].startswith("%TO.N,"):
            j += 1
        flash = re.fullmatch(r"X(-?\d+)Y(-?\d+)D03\*", lines[j])
        require(flash and pin and pin not in result, "ambiguous raw X2 terminal")
        result[pin] = dict(line=j+1, xy_mm=[int(v)/scale for v in flash.groups()])
    return result

def _holes(ref, row, physical, members, drills):
    group = [h for h in physical["drills"] if h.get("ref") == ref]
    ids = {h["physical_id"] for h in group}
    require(len(group) == len(ids) == row["site_count"] and sorted(row["site_ids"]) ==
            sorted([key] for key in ids) and ref not in physical["ref_issues"], "physical ID conflict")
    copper = {s: _x2_flashes(members[ext][1], ref) for s, ext in (("top", ".gtl"), ("bottom", ".gbl"))}
    require(all(len(pins) == len(group) for pins in copper.values()), "raw X2 count mismatch")
    holes = []
    for h in group:
        hit = drills[h["physical_id"]]
        pin = h["x2_pin"]
        require(h["state"] == "attributed" and not h["issues"] and h["plated"] is True
                and hit["plated"] is True and hit["function"] == "ComponentDrill"
                and h["pad_function"] == "COMPONENTPAD", "missing plated component drill")
        require(all(pin in pins and len(h["pad_ids"][s]) == 1
                    and math.dist(pins[pin]["xy_mm"], h["pad_xy_mm"][s]) <= EPS
                    for s, pins in copper.items()), "raw X2 pin or location mismatch")
        # Do not use an overlapping anonymous, NPTH or other component hole for clearance.
        for other in physical["drills"]:
            if other is not h:
                require(math.dist(other["drill_xy_mm"], h["drill_xy_mm"]) >
                        (other["diameter_mm"] + h["diameter_mm"])/2, "overlapping drills")
        holes.append(dict(h, drill_record=hit, x2_lines={s: v[pin]["line"] for s, v in copper.items()}))
    return holes

def _pose_from_evidence(frame, row, cp, fit, holes, thickness):
    """Only cross-check CPL against the independently registered library origin."""
    obs = row["observation"]
    t = frame["frame"]["accepted_transform"]
    cpl = anchors._forward([cp["x_mm"], cp["y_mm"]], t)
    a = fit["rotation_deg"]
    delta = abs((a - (t["rotation_deg"] + cp["rotation_raw"]) + 180) % 360 - 180)
    h = _only((h for h in holes if h["x2_pin"] == "1"), "nonunique X2 origin")
    require(obs and obs["vote"] is True and obs["hypothesis"] == "pad"
            and obs["coincident_pad_labels"] == ["1"] and obs["centroid_distance_mm"] > JOIN
            and math.dist(cpl, obs["mapped_xy_mm"]) <= EPS
            and math.dist(cpl, h["drill_xy_mm"]) <= JOIN
            and math.dist(fit["translation_mm"], h["drill_xy_mm"]) <= JOIN,
            "CPL does not uniquely corroborate the registered pin-one origin")
    require(number(cp["rotation_raw"]) and delta <= 0.5, "CPL rotation conflicts with physical alignment")
    pose = rigid_pose(cp["side"], a, fit["translation_mm"], thickness)
    return dict(pose, anchor_pin="1", anchor_hole=h["physical_id"], cpl_numeric_xy_mm=cpl,
                cpl_rotation_raw=cp["rotation_raw"], ccw_hypothesis_delta_deg=delta,
                cpl_distance_to_array_mean_mm=obs["centroid_distance_mm"])

def _seat_partition(shape, fp, seat_z):
    """Fixed zero-offset library datum corroborated by the actual underside and F.Fab span."""
    require(number(seat_z) and seat_z == 0 and shape.raw.ShapeType() == occ.TopAbs_SOLID
            and solid_volume(shape) > 0, "unsupported solid or seat datum")
    root = auto._tree(fp)
    points = [auto._numbers(line, key, (2,)) for line in auto._children(root, "fp_line")
              if auto._one(line, "layer") == ["F.Fab"] for key in ("start", "end")]
    require(points, "no fabrication outline")
    fab = anchors.bounds([(x, -y) for x, y in points])
    faces = list(horizontal(shape, seat_z, -1))
    require(faces and all(f.Area > EPS for f in faces), "missing downward support at library datum")
    boxes = [bounds(f) for f in faces]
    span = anchors.bounds([(b[i], b[i+1]) for b in boxes for i in (0, 3)])
    require(max(abs(x-y) for x, y in zip(fab, span)) <= EPS, "support and F.Fab extents disagree")
    # This prior helper intersects the whole BRep with the lower half-space and
    # checks that the complementary solid has nothing left in that half-space.
    lower = below_seat(shape, seat_z)
    return lower, dict(local_z_mm=seat_z, outward_support_normal_local=[0, 0, -1],
                       fab_bounds_step_xy_mm=fab, support_bounds_mm=boxes,
                       support_area_mm2=math.fsum(f.Area for f in faces), physical_seating_verified=False)

def _terminal_faces(solid, seat, direction):
    bb = bounds(solid)
    tip_z, root_z = (bb[2], bb[5]) if direction == -1 else (bb[5], bb[2])
    require(abs(root_z-seat) <= EPS and direction*(tip_z-seat) > EPS, "wrong signed lead extent")
    root = _only(horizontal(solid, seat, -direction), "missing or ambiguous lead root")
    tip = _only(horizontal(solid, tip_z, direction), "missing or ambiguous flat lead tip")
    require(min(root.Area, tip.Area) > EPS, "degenerate terminal face")
    return root, tip

def _map_terminals(lower, pads, pose, holes, thickness):
    """Assign physical STEP pieces in local space before using any board coordinates."""
    canonical = rigid_pose(pose["side"], pose["angle_deg"], pose["anchor_xy_mm"], thickness)
    require(all(digest(pose[k]) == digest(v) for k, v in canonical.items()), "non-rigid or stale pose")
    matrix, seat = pose["step_local_to_board"], pose["seat_board_z_mm"]
    direction = pose["insertion_axis_board"][2]
    n = len(pads)
    require(2 <= n <= anchors.MAX_SITES and n == len(lower.Solids) == len(holes)
            == len({h["physical_id"] for h in holes}) == len({p["pin"] for p in pads}),
            "lead, pad or unique hole count mismatch")
    origin = _only((p for p in pads if p["shape"] == "rect"), "ambiguous rectangular anchor")
    require(origin["pin"] == "1" and origin["xy"] == [0, 0], "unknown numbered local anchor")
    mapped, used, moved = [], set(), []
    for lead in lower.Solids:
        root, tip = _terminal_faces(lead, 0, -1)
        endpoints = [list(f.CenterOfMass) for f in (root, tip)]
        pad = _only((p for p in pads if all(math.dist(q[:2], [p["xy"][0], -p["xy"][1]]) <= EPS
                                             for q in endpoints)), "STEP root/tip to numbered pad mismatch")
        require(pad["kind"] == "thru_hole", "unsupported pad kind")
        mounted = placed(lead, matrix)
        moved.append(mounted)
        measured = _terminal_faces(mounted, seat, direction)
        board_xyz = [list(f.CenterOfMass) for f in measured]
        require(all(math.dist(_transform(matrix, q), value) <= EPS
                    for q, value in zip(endpoints, board_xyz)), "OCC transformation mismatch")
        hit = _only((h for h in holes if all(math.dist(q[:2], h["drill_xy_mm"]) <= JOIN
                                             for q in board_xyz)), "nonunique or displaced terminal")
        hid, pin = hit["physical_id"], pad["pin"]
        require(hid not in used and hit["x2_pin"] == pin and hit["plated"] is True
                and hit["state"] == "attributed" and not hit["issues"]
                and abs(hit["diameter_mm"]-pad["drill"]) <= JOIN
                and all(math.dist(q[:2], hit["pad_xy_mm"][s]) <= JOIN
                        for s in ("top", "bottom") for q in board_xyz),
                "terminal label, plating, drill or copper mismatch")
        if pin == "1":
            require(hid == pose["anchor_hole"] and math.dist(board_xyz[0][:2], pose["anchor_xy_mm"]) <= EPS,
                    "wrong physical anchor")
        used.add(hid)
        depth = direction * (board_xyz[1][2] - seat)
        require(depth > thickness + EPS, "lead does not traverse nominal thickness")
        # For these polyhedra the largest projected radius occurs at a vertex.
        # This extra witness may veto a pass. It never replaces the two OCC cuts.
        require(occ.polyhedral(mounted), "non-polyhedral lead")
        radius = max(math.dist(list(v.Point)[:2], hit["drill_xy_mm"]) for v in mounted.Vertexes)
        error = max(math.dist(q[:2], hit["drill_xy_mm"]) for q in board_xyz)
        mapped.append(dict(pin=pin, physical_id=hid, footprint_xy_mm=pad["xy"],
                           root_local_mm=endpoints[0], tip_local_mm=endpoints[1],
                           root_board_mm=board_xyz[0], tip_board_mm=board_xyz[1],
                           root_area_mm2=root.Area, tip_area_mm2=tip.Area,
                           lead_local_bounds_mm=bounds(lead), lead_board_bounds_mm=bounds(mounted),
                           volume_mm3=lead.Volume, projection_mm=depth,
                           beyond_opposite_face_mm=depth-thickness,
                           max_axis_error_mm=error, max_projected_radius_mm=radius,
                           radial_clearance_mm=hit["diameter_mm"]/2-radius))
    require(len(used) == n == len({t["pin"] for t in mapped}), "incomplete terminal bijection")
    complete = occ.compound(moved)
    require(abs(solid_volume(complete)-solid_volume(lower)) <= VOLUME_EPS, "incomplete rigid copy")
    return complete, sorted(mapped, key=lambda t: t["pin"].zfill(10))

def _sweep(complete, holes, shrink, clearance):
    """Board-space cut and common over the entire projection including the protruding tips."""
    require(number(shrink) and shrink in (0, SHRINK) and holes
            and len(holes) == len(complete.Solids), "invalid sweep parameters")
    bb = bounds(complete)
    lo, hi = bb[2]-1, bb[5]+1
    bores, cylinders = [], []
    for h in holes:
        xy, diameter = h["drill_xy_mm"], h["diameter_mm"]
        require(h["plated"] is True and point(xy) and number(diameter)
                and diameter > 2*shrink, "invalid plated bore")
        r = diameter/2 - shrink
        require(all(h["physical_id"] != b["physical_id"] and
                    math.dist(xy, b["xy_mm"]) > r + b["radius_mm"] for b in bores),
                "duplicate or overlapping bore")
        bores.append(dict(physical_id=h["physical_id"], xy_mm=xy, radius_mm=r))
        cylinders.append(occ.cylinder(r, hi-lo, (*xy, lo)))
    union = occ.compound(cylinders)  # pairwise disjoint, exact set union
    require(solid_volume(union) > 0, "invalid bore union")
    outside = complete.cut(union)
    inside = complete.common(union)
    total = solid_volume(complete)
    residual = solid_volume(outside)
    covered = solid_volume(inside)
    imbalance = abs(total-covered-residual)
    passed = (not outside.Vertexes and not outside.Solids and outside.Volume == residual == 0
              and len(inside.Solids) == len(holes) and imbalance <= VOLUME_EPS
              and clearance-shrink > EPS)
    return dict(passed=passed, radial_shrink_mm=shrink, bores=bores, bore_z_range_mm=[lo, hi],
                min_radial_clearance_mm=clearance-shrink, total_mm3=total, inside_mm3=covered,
                outside_mm3=residual, outside_solids=len(outside.Solids),
                outside_bounds_mm=[bounds(s) for s in outside.Solids], volume_balance_error_mm3=imbalance)

def inspect_geometry(shape, fp, pads, pose, holes, thickness, *, seat_z=0):
    """Low-level geometric diagnostic. No mesh or source trust is granted by this function."""
    lower, seat = _seat_partition(shape, fp, seat_z)
    mounted, terminals = _map_terminals(lower, pads, pose, holes, thickness)
    clearance = min(t["radial_clearance_mm"] for t in terminals)
    nominal = _sweep(mounted, holes, 0, clearance)
    conservative = _sweep(mounted, holes, SHRINK, clearance)
    return dict(engine="OCCT via OCP", ocp=occ.version,
                method="complete STEP half-space common, signed rigid placement, disjoint cylinder union cut + common",
                step_local_bounds_mm=bounds(shape), step_volume_mm3=solid_volume(shape),
                step_board_bounds_mm=bounds(placed(shape, pose["step_local_to_board"])),
                seat=seat, below_seat_board_bounds_mm=bounds(mounted),
                below_seat_solids=len(lower.Solids), below_seat_mm3=solid_volume(lower),
                terminal_labels="measured local root and tip to numbered footprint to both X2 faces",
                terminals=terminals, max_axis_error_mm=max(t["max_axis_error_mm"] for t in terminals),
                unique_physical_mapping=True, complete_below_seat=True,
                nominal=nominal, conservative=conservative,
                passed=nominal["passed"] and conservative["passed"], manufacturing_tolerance=False)

def _passed(g):
    return (g["passed"] is True and g["complete_below_seat"] is True
            and g["unique_physical_mapping"] is True
            and all(g[k]["passed"] is True and g[k]["outside_mm3"] == 0
                    and g[k]["outside_solids"] == 0 and g[k]["radial_shrink_mm"] == r
                    and g[k]["volume_balance_error_mm3"] <= VOLUME_EPS
                    for k, r in (("nominal", 0), ("conservative", SHRINK))))
