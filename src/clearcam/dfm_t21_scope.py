"""Bind T21.01 to a complete, current nominal BOM/CAD population superset."""
from hashlib import sha256
import json
from pathlib import Path

from .dfm_t21_parts import verified_parts


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def _file(path):
    p = Path(path).absolute()
    if not p.is_file() or p.is_symlink() or p.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("T21.01 源文件不可核对")
    return [str(p), sha256(p.read_bytes()).hexdigest()]


def begin(board, bom, cpl, confirmed, library, library_confirmed):
    """Snapshot before parsing. A change during/between audits invalidates the proof."""
    if library is not None and library_confirmed is not True:
        raise ValueError("需单独确认 T21.01 补充物料库的 SKU、MPN、规格分类及来源")
    if confirmed is not True or Path(bom).suffix.lower() not in {".csv", ".tsv", ".xlsx"}:
        return None
    from .dfm_mask_bridge import fingerprint
    key = fingerprint(board)
    if not key:
        return None
    try:
        files = [_file(bom), _file(cpl)]
    except (OSError, ValueError):
        return None
    if library is not None:
        files.append(_file(library))
    return dict(board_key=key, files=files)


def _source_key(report, data):
    # native_cad_explained is UI annotation added after this audit.
    fields = {k: v for k, v in report.items() if k not in ("t21_source", "native_cad_explained")}
    return _digest([fields, data])


def bind_source(report, binding, bom, skus):
    report["t21_source"] = None
    if not binding:
        return
    files = binding["files"]
    library = verified_parts(files[2][0] if len(files) == 3 else None)
    materials = {}
    for ref in bom.index:
        sku=skus.get(ref)
        if ref in bom.skus and bom.skus[ref] not in ("","-",sku):
            return
        code=bom.materials.get(ref)
        supplier=library.get(sku)
        internal=library.get("material:"+code) if code else None
        if supplier and internal and any(supplier[k]!=internal[k] for k in ("mpn","nominal_package","scope")):
            return
        if internal and sku and not supplier:
            return
        part=supplier or internal
        if part and ref in bom.mpns and bom.mpns[ref]!=part["mpn"]:
            return
        materials[ref]=dict(sku=sku,part=part,material_code=code)
    data = dict(binding, materials=materials)
    report["t21_source"] = dict(data=data, key=_source_key(report, data))


def _classify(c, material):
    """Exclude by positive CAD contact identities or verified large package only."""
    sku, part = material["sku"], material["part"]
    declared = c["lcsc_properties"]
    mpns = c["mpn_properties"]
    if (len(declared) > 1 or declared and (declared[0] is None or declared[0] not in ("", "-", sku))
            or len(mpns) > 1 or part and mpns and mpns[0] != part["mpn"]
            or {"dnp", "exclude_from_bom"}.intersection(c["attributes"])):
        return None
    contacts = [p for p in c["pads"] if p["kind"] in {"smd", "thru_hole", "connect"}
                and p["pin"].strip() and {"F.Cu", "B.Cu", "*.Cu"}.intersection(p["layers"])]
    pins = {p["pin"].strip().upper() for p in contacts}
    row = dict(ref=c["ref"], side=c["side"], contacts=len(contacts),
               distinct_pins=len(pins), cad_sku=declared[0] if declared else None, **material)
    if len(pins) > 2:
        if part and part["scope"] == "small_two_terminal":
            return None
        return dict(row, classification="multi_pin")
    if not part or len(contacts) != 2 or len(pins) != 2:
        return None
    if part["scope"] == "larger":
        return dict(row, classification="larger")
    from .dfm_kicad_cad import _nominal_mount
    if (_nominal_mount(c) != "SMT" or len(c["pads"]) != 2 or pins != {"1", "2"}
            or any(p["drill_present"] or p["shape"] not in {"circle", "oval", "rect", "roundrect"}
                   or not p.get("size_mm") or p["shape"] == "roundrect" and "rratio" not in p
                   for p in contacts)):
        return None
    a, b = contacts
    centered = a["local_x"] == -b["local_x"] and a["local_y"] == -b["local_y"]
    same = (a["size_mm"] == b["size_mm"] and a["shape"] == b["shape"]
            and a.get("rratio") == b.get("rratio")
            and (a["rotation_raw"] - b["rotation_raw"]) % 180 == 0)
    return dict(row, classification="small_two_terminal", cad_symmetric=centered and same)


def _design_key(data, inventory, maps):
    return _digest([data, inventory["enabled"], inventory["complete"], inventory["records"],
                    inventory["paste_only"], inventory["issues"], inventory.get("npth_inventory"), maps])


def design(source, cad, records, inventory, maps):
    """Only this rule needs the complete reference set, including BOM-only refs."""
    proof = source.get("t21_source")
    native = inventory.get("npth_inventory")
    if not isinstance(proof, dict) or not native or not inventory["complete"]:
        return None
    data = proof.get("data")
    if not data or proof.get("key") != _source_key(source, data) or data["board_key"] != native["board_key"]:
        return None
    refs = set(data["materials"])
    byref = {c["ref"]: c for c in cad["footprints"]}
    if (not refs or set(byref) != refs or len(byref) != len(cad["footprints"])
            or source["bom_issues"] or source["bom_duplicate_refs"] or source["bom_dnp_refs"]
            or source["placement_only"] or source["gerber_only"]
            or len(records) != source["matched_refs"] or any(
                r["state"] != "cad_anchor_agrees" or r["source_state"] != "pad_envelope_agrees"
                for r in records)):
        return None
    placements = {r["ref"]: r for r in records}
    rows = []
    for ref in sorted(refs):
        row = _classify(byref[ref], data["materials"][ref])
        if not row:
            return None
        if row["classification"] == "small_two_terminal":
            placement = placements.get(ref)
            if not placement or placement["cad_offset_mm"] != 0:
                return None
        rows.append(row)
    files = data["files"] + [[str(Path(native["cad_file"]).absolute()), native["cad_sha"]]]
    scope = dict(files=files, board_key=data["board_key"], rows=rows)
    return dict(data=scope, key=_design_key(scope, inventory, maps))


def current_rows(board, inventory, maps):
    from .dfm_mask_bridge import fingerprint
    proof = inventory.get("t21_scope")
    if not proof or not maps:
        return None
    data = proof["data"]
    if (proof["key"] != _design_key(data, inventory, maps)
            or data["board_key"] != fingerprint(board)
            or any(_file(path) != [path, digest] for path, digest in data["files"])):
        return None
    return data["rows"]
