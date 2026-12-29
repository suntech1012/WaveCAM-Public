"""A deliberately narrow opt-in for two-terminal, non-polar chip R/Cs.

This is post-validation of one existing SOP result. Never re-rank, repair
a pose, edit the library or export a substitution as an exact placement.
"""
import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import StringIO
import json
from math import isfinite
from pathlib import Path
import re

from .direct_contacts import primary, pad_shapes
from .direct_step import mesh_step
from .viewer3d_assembly import MAX_MODELS, MAX_TRIANGLES, need, safe_models

CATEGORY = "RC_CONTACT_STATIC"
DENIED = dict(static_reference_only=True, production_approved=False, assembly_approved=False,
              manufacturing_allowed=False, animation_allowed=False, physical_fit_verified=False,
              exact_placement_allowed=False, substitutable=False, footprint_verified=False,
              automatic_on_board_display=False, exact_3d_allowed=False)


@dataclass(frozen=True)
class Part:
    family: str
    manufacturer: str
    value: str
    volts: int | None
    lwh_mm: tuple
    tolerance_mm: tuple
    url: str
    document_sha256: str


# Reviewed *full ordering codes*, including packaging. No family/prefix lookup,
# designator list, assumed package height, SKU lookup or live web dependency.
def _mlcc(value, volts, path, digest):
    return Part("C", "Samsung Electro-Mechanics", value, volts, (1.60,.80,.80), (.10,.10,.10),
                "https://product.samsungsem.com/" + path, digest)


def _chip(value):
    # Uniroyal V3, Feb 12 2019, pp. 2 (WA/F + four digits), 4 (0603).
    return Part("R", "Uniroyal", value, None, (1.60,.80,.45), (.10,.10,.10),
                "https://datasheet.lcsc.com/datasheet/pdf/0a975aaa49b7c97f38a963127be4a823.pdf",
                "11cd644d5d8a34a6d12775afb80bf58d8fc11f0c3b700dbd0f7a59942ceaa5ef")


PARTS = {
    "CL10B103KC8NNNC": _mlcc("10nF", 100, "mlcc/CL10B103KC8NNN.do",
        "ff7b0ddff5511b090e66707a839e87e9d7c1b9340430c0b4f65eee7b34ea27cb"),
    "CL10B474KA8NNNC": _mlcc("470nF", 25, "cn/mlcc/CL10B474KA8NNN.do",
        "bf8ad0872f4275a6e16132d7f6550efb4c69b5541be0efa7cb95803b9540d279"),
    "CL10B104KC8NNNC": _mlcc("100nF", 100, "mlcc/CL10B104KC8NNN.do",
        "6b84f316fc8d0155202b19b8b462b2022c041d1c6ef1acc42c9d78d1979dc997"),
    "CC0603KRX7R9BB104": Part("C", "Yageo", "100nF", 50, (1.60,.80,.80), (.10,.10,.10),
        "https://yageogroup.com/download/specsheet/CC0603KRX7R9BB104",
        "b774693d3ee848435c1bda386fb8bac4115b2d621d34a23be6ba37eccc28ed59"),
    "0603WAF1002T5E": _chip("10kΩ"),
    "0603WAF1001T5E": _chip("1kΩ"),
    "0603WAF4302T5E": _chip("43kΩ"),
    "0603WAF6202T5E": _chip("62kΩ"),
}


def known_columns(raw):
    """Unknown polarity/rating/status columns cannot silently disappear in normalization."""
    allowed = {"bom": {"Designator","Reference","Value","Qty","Footprint","MPN","LCSC"},
               "cpl": {"Ref","Val","Package","PosX","PosY","Rot","Side","MPN","LCSC"}}
    try:
        for key, names in allowed.items():
            data = csv.reader(StringIO(raw[key].decode("utf-8-sig"), newline=""), strict=True)
            header = next(data)
            if (not header or len(set(header)) != len(header)
                    or set(header) - names - {"DNP","Fitted","Board Revision"}
                    or any(len(r) != len(header) for r in data)):
                return False
        return True
    except (UnicodeError, StopIteration, csv.Error):
        return False


def identity(ref, row, upstream):
    b, c = upstream["bom"], upstream["cpl_records"][0]
    need(upstream["dnp"] is False and c["dnp"] is False and not c["issue"]
         and b["state"] in {"unknown","normal"} and upstream["fitted"] is not False
         and row["identity"]["fitted"] is not False and ref == upstream["ref"] == c["ref"],
         "装配状态或位号冲突")
    code = b["mpn"]
    part = PARTS.get(code)
    need(part and row["identity"]["mpn"] == code and (not c.get("mpn") or c["mpn"] == code), "无可信完整非极性 R/C 料号证据")
    short = part.family + "0603"
    need(b["footprint"] and re.fullmatch(part.family + r"[0-9]+",ref)
         and c["footprint"] == short and b["footprint"].split(":")[-1] == short
         and (not b["brand"] or b["brand"] == part.manufacturer)
         and (not b["sku"] or re.fullmatch(r"C[0-9]+", b["sku"])),
         "料号类别、厂家或封装不符")
    value = b["value"]
    need(value and value == c["value"] and value == row["identity"]["value"], "BOM/CPL 数值缺失或冲突")
    match = re.fullmatch(re.escape(part.value) + r"(?: +([1-9][0-9]{0,4}) *V)?", value)
    need(match, "数值与厂家料号冲突或含未核实标注")
    volts = int(match[1]) if match[1] else None
    need(volts is None or volts == part.volts,
         f"额定值冲突 · BOM {volts} V / 厂家 {part.volts} V" if part.volts else "额定值无法核实")
    pos = row["position"]
    need([c["x_mm"],c["y_mm"]] == list(pos["cpl_xy_mm"])
         and c["rotation_raw"] == pos["cpl_rotation_raw"] and c["side"] == pos["side"],
         "原始 CPL 坐标、面或角度不一致")
    return part, dict(mpn=code, specification=asdict(part), bom_value=value, bom_volts=volts,
                      bom_fit_state=b["state"], cpl_dnp=c["dnp"],
                      bom_row=b["source_rows"][0], cpl_row=c["source_row"], rotation_raw=c["rotation_raw"])


def dimensions(part, dims):
    from ._sop.sop_universal_model_match import compare_body
    target, tol = part.lwh_mm, part.tolerance_mm
    need(all(len(a) == 3 and all(type(x) in (int,float) and isfinite(x) and x > 0 for x in a)
             for a in (target, tol, dims)), "需独立的长、宽、高及公差证据")
    checks = [compare_body([x + k*t for x,t in zip(target,tol)], dims) for k in (0,-1,1)]
    need(all(p["height"] == "COMPARED" and p["similar_eligible"] for p in checks),
         "尺寸或公差端点的三轴相似度未达 70%")
    return dict(nominal_ratio=checks[0]["min_over_max"],
                worst_ratio=[min(v) for v in zip(*(p["min_over_max"] for p in checks))])


_OPEN = {"angle_agreement_unverified","board_thickness_unverified","engineering_alternative_only",
         "face_direction_pin1_or_conventions_not_attested","origin_agreement_unverified",
         "pitch_or_layout_conflict","unique_pin1_not_verified"}


def bindings(row, best, part):
    """Accept pad-style variants only if all share one verified, unshifted STEP."""
    need(len(row["ranked"]) == 1 and not row["unavailable_or_rejected"]
         and all(row[flag] is False for flag in ("assembly_approved", "production_approved",
                 "animation_allowed", "manufacturing_allowed", "physical_fit_verified",
                 "exact_placement_allowed", "automatic_on_board_display", "substitutable"))
         and row["pose"]["status"] == "BLOCKED" and set(row["pose"]["blockers"]) == _OPEN
         and row["pose"]["model_sha256"] == best["source_sha256"] and row["denominator_eligible"],
         "存在其他候选、缺件或未排除的姿态冲突")
    lib = {"R":"Resistor_SMD","C":"Capacitor_SMD"}[part.family]
    stem = part.family + "_0603_1608Metric"
    fp = lib + ":" + stem
    for entry in [best, *best["other_bindings"]]:
        p = entry["pattern"]
        need(entry["mount"] == "SMT" and entry["status"] == "AVAILABLE"
             and entry["tier"] == "NOMINAL_STANDARD" and entry["basis"] == "package_class_value_x2_pitch"
             and entry["step_bytes_checked"] and entry["footprint_bytes_checked"]
             and entry["source_sha256"] == best["source_sha256"]
             and entry["path"] == f"{lib}.3dshapes/{stem}.step"
             and re.fullmatch(fp + r"(?:_Pad[0-9.]+x[0-9.]+mm_HandSolder)?", entry["footprint"])
             and p["local_sites"] == p["physical_sites"] == 2 and p["rigid_solutions"] == 0
             and p["blockers"] == ["pitch_or_layout_conflict"], "封装绑定或模型身份不唯一")
        yield entry


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _seal(evidence):
    return sha256(_encode({k:evidence[k] for k in ("sources","geometry","rc_pending","accepted")})).digest()


@dataclass(frozen=True)
class Pending:
    assets: bytes
    seal: bytes
    cache: tuple

    def include(self, loaded, evidence, refs):
        from ._sop.generic_import import _plain
        from ._sop.sop_universal_model_match import checked
        need(self.seal == sha256(_seal(evidence) + self.assets).digest(), "R/C 静态证据已改变")
        proofs = evidence["rc_pending"]
        need(type(refs) in (tuple,list) and refs and all(type(r) is str for r in refs)
             and len(refs) == len(set(refs)) and set(refs) <= set(proofs), "需逐个确认本版可装的 R/C 位号")
        for record in self.cache:
            _plain(record[0])
            checked(*record)
        available = json.loads(self.assets)
        assets, models = dict(loaded.get("smt_assets",{})), list(loaded.get("smt_models",[]))
        for ref in refs:
            p = proofs[ref]
            name = p["asset"]
            asset = available[name]
            need(assets.setdefault(name,asset) == asset, "同名模型资产不一致")
            models.append(dict(ref=ref, **{k:p[k] for k in ("asset","side","angle","xy","source_sha256")},
                               production_approved=False))
        # Stay local. An untagged .wcsop would lose the weaker category.
        # Run the standard WaveCAM scene validator over the combined result.
        board = loaded["board"]
        scene = dict(schema="pcba-sop-interactive-review/1", production_approved=False,
                     board=dict(bounds=list(board["bounds"]), thickness=board["thickness"]),
                     models=loaded.get("models",[]), smt_models=models, smt_assets=assets)
        data = safe_models(scene,board["thickness"])
        data.pop("source_bounds")
        selected = set(refs)
        for model in data["smt_models"]:
            if model["ref"] in selected:
                model.update(category=CATEGORY, operator_confirmed_fitted=True, **DENIED)
        return {**loaded, **data, "rc_static_refs":list(refs), **DENIED}


def prepare(rows, report, raw, profile, contact, evidence):
    from ._sop.sop_universal_model_match import checked
    pending, issues = {}, {}
    evidence.update(rc_pending=pending, rc_blocked=issues)
    eligible = [r for r,why in evidence["rejected"].items()
                if why == "pitch_or_layout_conflict" and re.fullmatch(r"[RC][0-9]+",r)]
    if not eligible:
        return None
    supported = known_columns(raw) and report["same_revision_asserted"] is True
    meshes, layouts, assets, pins = {}, {}, {}, set()
    triangles = evidence["triangles"]
    for ref in eligible:
        try:
            row, upstream = rows[ref], report["rows"][ref]
            best = primary(row,upstream)
            need(supported, "未核实的极性、额定值或其他来源列")
            part, identity_proof = identity(ref,row,upstream)
            entries = list(bindings(row,best,part))
            pin = best["source_sha256"]
            step = (profile.model_root, best["path"], pin, 64 << 20)
            if pin not in meshes:
                meshes[pin] = mesh_step(checked(*step), Path(best["path"]).stem, pin)
            asset, soles, dims = meshes[pin]
            ratios = dimensions(part,dims)
            records, proofs = [step], []
            for entry in entries:
                lib, short = entry["footprint"].split(":")
                fp = (profile.footprint_root, f"{lib}.pretty/{short}.kicad_mod",
                      entry["footprint_sha256"], 131072)
                if fp not in layouts:
                    layouts[fp] = pad_shapes(checked(*fp),entry)
                proofs.append(contact.verify_rc(ref,row,layouts[fp],soles))
                records.append(fp)
            name = asset["name"]
            need(name not in assets or assets[name]["source_sha256"] == pin, "同名模型来源不同")
            need(triangles + len(asset["faces"]) <= MAX_TRIANGLES
                 and len(evidence["accepted"]) + len(pending) < MAX_MODELS, "静态参考超过渲染上限")
            pending[ref] = dict(category=CATEGORY, operator_confirmation_required=True,
                **DENIED, **identity_proof, **ratios, **proofs[0], asset=name, source_sha256=pin,
                step_envelope_mm=dims, colors=sorted({f[0] for f in asset["faces"]}),
                step_triangles=len(asset["faces"]),
                footprints={e["footprint"]:e["footprint_sha256"] for e in entries},
                original_reason=evidence["rejected"][ref])
            triangles += len(asset["faces"])
            assets[name] = asset
            pins.update(records)
        except (ValueError,OSError,KeyError,TypeError,IndexError,RuntimeError) as exc:
            issues[ref] = str(exc) or type(exc).__name__
    if pending:
        data = _encode(assets)
        return Pending(data, sha256(_seal(evidence) + data).digest(), tuple(sorted(pins)))
    return None
