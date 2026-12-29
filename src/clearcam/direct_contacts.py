"""Additional physical evidence for a single *existing* SOP choice.

No search, ranking, pose correction, or assembly/placement approval. Both
the diagnostic and its blocked flags remain intact. Static review requires
the operator's own datum and side confirmation plus the checks below.
"""
from collections import defaultdict
from math import atan2, degrees, dist, isfinite

from shapely import union_all
from shapely.affinity import rotate, translate
from shapely.geometry import Point, Polygon, box

from .viewer3d_assembly import need

EPS = .002  # SOP reciprocal pad-centre tolerance, mm


def primary(row, upstream):
    """Refuse ambiguity and unverified substitutions before loading any BRep."""
    problems = row["excluded"] or row["lookup_blockers"] or row["position"]["blockers"]
    need(not problems, " / ".join(problems))
    need(not upstream["dnp"] and upstream["status"] == "unverified"
         and len(upstream["cpl_records"]) == 1 and len(upstream["bom"]["source_rows"]) == 1,
         "位号、装配状态或来源有冲突")
    b, c = upstream["bom"], upstream["cpl_records"][0]
    for k, v in b["source_records"][0]["fields"].items():
        need(len({x["raw"] for x in v if x["raw"] is not None}) <= 1, f"BOM {k} 冲突")
    for k, l in (("mpn","mpn"), ("sku","lcsc_sku"), ("value","value")):
        need(not b.get(k) or not c.get(l) or b[k].strip() == c[l].strip(), f"BOM/CPL {k} 冲突")
    need(row["position"]["status"] == "NOMINAL" and row["ranked"], "无唯一名义位置或候选")
    best = row["ranked"][0]
    need(best["rank"] == 1 and best["tier"] == row["lookup"] and best["status"] == "AVAILABLE"
         and best["footprint_bytes_checked"] and best["step_bytes_checked"]
         and all(x["score"] < best["score"] for x in row["ranked"][1:]),
         "候选不唯一或缺原始文件")
    need(best["mount"] in {"SMT","DIP"}, "安装类型未知")
    return best


def candidates(row, upstream):
    best = primary(row, upstream)
    approximate = best["tier"] in {"SIMILAR_STATIC", "NOMINAL_STANDARD"}
    need(approximate or best["tier"] in {"DECLARED_FOOTPRINT", "EXACT_STANDARD", "EXACT_MPN"},
         "仅有布局线索")
    p, pose = best["pattern"], row["pose"]
    extra = set(p["blockers"]) - {"pad_outline_not_verified"}
    need(not extra, " / ".join(sorted(extra)))
    need(not best["other_bindings"], "同模型存在多个封装绑定")
    if approximate:
        from ._sop.sop_universal_model_match import compare_body
        body = best.get("body") or {}
        need(body.get("target_mm") and body.get("candidate_mm"), "近似件缺独立本体尺寸")
        proof = compare_body(body["target_mm"], body["candidate_mm"])
        need(proof["similar_eligible"] and proof["height"] == "COMPARED", "近似件三轴尺寸未达 70% 或证据不足")
    # Only these open items have separate evidence below. Preserve all
    # other upstream conflicts, including a clockwise-only angle match.
    pending = {"board_thickness_unverified", "face_direction_pin1_or_conventions_not_attested",
               "pad_outline_not_verified"}
    if approximate:
        pending.add("engineering_alternative_only")
    extra = set(pose["blockers"]) - pending
    need(not extra, " / ".join(sorted(extra)))
    need(p["rigid_solutions"] == 1 and p["pin1_xy_mm"] and p["max_center_delta_mm"] <= EPS
         and pose["origin_delta_mm"] <= EPS and pose["ccw_delta_deg"] <= .5
         and pose["model_sha256"] == best["source_sha256"], "引脚、方向或原点不唯一")
    return best


def _copper(f):
    from ._sop.binding import _flash_poly
    ap = f.aperture
    if not ap.macro_geometry:
        return _flash_poly(f)
    # Positive, already certified WaveCAM macro primitives. A Qt path union
    # flattens the arcs too early for the 2 micron comparison.
    need(f.polarity == "D" and ap.hole == 0, "无效光圈")
    atoms = []
    for a in ap.macro_geometry:
        if a[0] == "P":
            shape = Polygon(a[1])
        elif a[0] == "C":
            _, d, x, y, _ = a
            shape = Point(x, y).buffer(d/2, quad_segs=96)
        elif a[0] == "R":
            _, w, h, x, y, _ = a
            shape = box(x-w/2, y-h/2, x+w/2, y+h/2)
        else:
            raise ValueError("未知宏图元")
        need(shape.is_valid and shape.area > 0, "宏图元无效")
        atoms.append(rotate(shape, a[-1]+ap.rotation, origin=(0,0)))
    full = translate(union_all(atoms), f.center.x, f.center.y)
    need(full.is_valid and full.geom_type == "Polygon" and not full.interiors, "焊盘轮廓不连续")
    return full


def pad_shapes(raw, best):
    from ._sop.sop_universal_model_match import _package, _children, _numbers, _tree
    info = _package(raw, best["footprint"], "SMT")
    need(info["models"][best["path"]] and not info["pad_issue"], "模型基准或焊盘不明确")
    nodes = [node for node in _children(_tree(raw), "pad") if "F.Cu" in _children(node, "layers")[0]]
    pads = []
    for node, p in zip(nodes, info["pads"], strict=True):
        need(p["pin"] == node[1], "焊盘序号不一致")
        x, y = (v/2 for v in p["size"])
        if p["shape"] == "rect":
            shape = box(-x,-y,x,y)
        elif p["shape"] in {"oval", "circle"}:
            from shapely.geometry import LineString
            r = min(x,y)
            base = Point(0,0) if x == y else LineString([(-x+r,-y+r), (x-r,y-r)])
            shape = base.buffer(r, quad_segs=96)
        elif p["shape"] == "roundrect":
            ratio, = _numbers(node, "roundrect_rratio", (1,))
            need(0 < ratio < .5, "圆角半径不受支持")
            r = 2*min(x,y)*ratio
            shape = box(-x+r,-y+r,x-r,y-r).buffer(r, quad_segs=96)
        else:
            raise ValueError("不支持的焊盘")
        # KiCad PCB coordinates have +Y down. The STEP root has +Y up.
        center = (p["xy"][0], -p["xy"][1])
        pads.append((p["pin"], center, translate(rotate(shape, p["rotation"], origin=(0,0)), *center)))
    return pads


class Contacts:
    def __init__(self, board, solid):
        self.material = union_all([Polygon(r[0], r[1:]) for r in solid["polygons"]])
        self.thickness = solid["thickness"]
        self.sites = defaultdict(dict)
        self.safe = set()
        for side, kind in (("top","顶层线路"), ("bottom","底层线路")):
            layers = [(i,l) for i,l in enumerate(board.layers) if l.kind == kind]
            if len(layers) == 1:
                i, layer = layers[0]
                if (not layer.negative and all(o.polarity == "D" for group in
                        (layer.flashes,layer.draws,layer.regions) for o in group)
                        and not any(not w.startswith("已忽略 ") for w in layer.warnings)):
                    self.safe.add(side)
                for j, f in enumerate(layer.flashes):
                    if f.component_ref:
                        self.sites[f.component_ref][f"L{i}:F{j}"] = (side, f)

    def verify(self, ref, row, best, pads, soles):
        return self._verify(ref, row, best["pattern"]["site_map"], pads, soles,
                            pin1=best["pattern"]["pin1_xy_mm"])

    def verify_rc(self, ref, row, pads, soles):
        """Match labelled X2 sites without solving for a better pose or permuting pins."""
        pos = row["position"]
        sites = self.sites[ref]
        need(len(sites) == len(pads) == len(soles) == 2 and pos["method"] == "CPL+X2_centroid"
             and not pos["drill_ids"] and set(pos["site_ids"]) == set(sites)
             and sorted(pos["pin_labels"]) == ["1", "2"], "需两个唯一 X2 贴片端子")
        mapping = sorted((f.pin_number, sid) for sid, (_, f) in sites.items())
        pads = sorted(pads, key=lambda p: p[0])
        need(mapping == sorted(zip(pos["pin_labels"],pos["site_ids"], strict=True))
             and [n for n, _ in mapping] == [p[0] for p in pads] == ["1", "2"]
             and all(f.aperture.pad_function.upper() == "SMDPAD" for _, f in sites.values()),
             "R/C 引脚编号或用途不符")
        (x, y), (u, v) = [p[1] for p in pads]
        need(x < 0 < u and max(abs(x+u), abs(y), abs(v)) < 1e-9
             and pads[0][2].disjoint(pads[1][2]), "官方焊盘非独立对称双端")
        centers = [sites[s][1].center for _, s in mapping]
        a, b = [(p.x, p.y) for p in centers]
        mid = [(p+q)/2 for p,q in zip(a,b)]
        pitch = dist(a,b)
        raw = pos["cpl_rotation_raw"]
        err = abs((degrees(atan2(b[1]-a[1], b[0]-a[0])) - raw + 180) % 360 - 180)
        need(pitch > 0 and dist(mid,pos["cpl_xy_mm"]) <= EPS and err <= .5,
             "实际引脚 1→2 与 CPL 原点或角度不符")
        need(all(len(r) == 4 and all(map(isfinite,r)) and r[2] > r[0] and r[3] > r[1] for r in soles)
             and box(*soles[0]).disjoint(box(*soles[1])), "端子底面相交或无效")
        proof = self._verify(ref, row, mapping, pads, soles, pin1=a, rc=True)
        return dict(**proof, pad_centers_mm=[a,b], pitch_mm=pitch, official_pitch_mm=u-x,
                    angle_error_deg=err, origin_error_mm=dist(mid,pos["cpl_xy_mm"]))

    def _verify(self, ref, row, mapping, pads, soles, *, pin1, rc=False):
        from ._sop.binding import _pose, rigid_pose, _transform
        pos = row["position"]
        side, xy, angle = pos["side"], pos["cpl_xy_mm"], pos["cpl_rotation_raw"] % 360
        sites = self.sites[ref]
        need(side in self.safe and dist(xy,pos["nominal_xy_mm"]) <= EPS, "外层极性、面或原点不符")
        need(len(mapping) == len(sites) == len(pads) == len(soles)
             and {s for _,s in mapping} == set(sites), "X2、封装与 STEP 底部接触面数量不符")
        matrix = rigid_pose(side,angle,xy,self.thickness)["step_local_to_board"]
        def placed(poly):
            return Polygon([_pose(xy,angle,side,p) for p in poly.exterior.coords])
        actual, local, worst = [], [], 0.
        for (pin, sid), (number, center, expected) in zip(mapping, pads, strict=True):
            face, f = sites[sid]
            need(pin == number == f.pin_number and face == side
                 and f.aperture.pad_function.upper() in {"SMDPAD","HEATSINKPAD","COMPONENTPAD","CONNECTORPAD"},
                 "X2 侧面、引脚或焊盘用途不符")
            error = dist(_pose(xy,angle,side,center), (f.center.x,f.center.y))
            worst = max(worst,error)
            a = _copper(f)
            if rc:
                # The numbered pair may differ only in axial pitch and land style.
                dx, dy = f.center.x-xy[0], f.center.y-xy[1]
                ax, ay = matrix[0][0], matrix[1][0]
                need((dx*ax + dy*ay)*center[0] > 0 and abs(dx*ay - dy*ax) <= EPS
                     and a.is_valid and self.material.covers(a)
                     and a.centroid.distance(Point(f.center.x,f.center.y)) <= EPS,
                     "实际焊盘偏轴、越界或与孔槽相交")
            else:
                b = placed(expected)
                need(error <= EPS and a.buffer(EPS).covers(b) and b.buffer(EPS).covers(a),
                     "实际焊盘与官方封装轮廓或中心不符")
            actual.append(a)
            local.append(expected)
        if rc:
            need(actual[0].disjoint(actual[1]), "两个铜焊盘相交")
        details = {}
        used = set()
        for rect in soles:
            land = box(*rect)
            world = Polygon([_transform(matrix, [x,y,0])[:2] for x,y in land.exterior.coords])
            need(self.material.covers(world), "接触面越界或与孔槽相交")
            hits = [i for i, a in enumerate(actual) if a.intersection(world).area > 1e-10]
            need(len(hits) == 1 and hits[0] not in used and actual[hits[0]].buffer(1e-6).covers(world)
                 and local[hits[0]].buffer(1e-6).covers(land), "STEP 接触面溢出、重复或错位")
            if rc:
                i = hits[0]
                # No enlargement of the true copper or of the library pads.
                need(actual[i].covers(world) and local[i].covers(land),
                     "端子未完全落在对应真实焊盘与原封装上")
                details[mapping[i][0]] = dict(site=mapping[i][1], local_bounds_mm=rect,
                    corners_mm=list(world.exterior.coords)[:-1], copper_area_mm2=actual[i].area,
                    terminal_area_mm2=world.area, clearance_mm=world.distance(actual[i].boundary))
            used.add(hits[0])
        return dict(contacts=len(used), center_error_mm=worst, side=side, xy=xy, angle=angle,
                    pin1_xy_mm=pin1, matrix=matrix, **({"terminals": details} if rc else {}))
