"""Pinned public Superior tab-separated placement regression, never production."""
import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

PINS = {
    "gerber": "13854f5d7af4681a44d66eea5f4d4c044d4430eecbc8e855e9a0e092ece4d835",
    "bom": "9de4b0179e4b39d1e82f6124c12d7ff15be5d58beddf528c079ed96d23adffaf",
    "cpl": "533f3f8aa0f018bc28984128dd2c348b70a915f31d55cf21f2caf6124ea179b7",
}

def require(ok):
    if not ok:
        raise ValueError("Pinned public CPL regression failed")

def verified_paths(gerber, bom, cpl):
    paths = dict(zip(PINS, map(Path, (gerber, bom, cpl))))
    for key, path in paths.items():
        require(path.is_file() and 0 < path.stat().st_size <= 2 << 20)
        require(sha256(path.read_bytes()).hexdigest() == PINS[key])
    return paths

def check_exact_records(path, records):
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        expected = [
            (row["Designator"], float(row["Mid X"]), float(row["Mid Y"]),
             row["Layer"].lower(), float(row["Rotation"]), no)
            for no, row in enumerate(csv.DictReader(fh, delimiter="\t"), 2)
        ]
    require(len(expected) == len(records) == 62 and not any(row.get("issue") for row in records))
    actual = [(row["ref"], row["x_mm"], row["y_mm"], row["side"],
               row["rotation_raw"], row["source_row"]) for row in records]
    require(actual == expected and len({row[0] for row in actual}) == 62)
    return len(actual)

def native_source_check(gerber, bom, cpl):
    from .archive import load_archive
    from .dfm_bom import read_bom
    from .dfm_source_association import audit_sources, read_native_placement
    paths = verified_paths(gerber, bom, cpl)
    board = load_archive(paths["gerber"])
    require(len(board.layers) == 9)
    refs = read_bom(paths["bom"]).index
    records = read_native_placement(paths["cpl"], "mm")
    count = check_exact_records(paths["cpl"], records)
    require(set(refs) == {row["ref"] for row in records})
    audit = audit_sources(board, paths["bom"], paths["cpl"], unit="mm", confirmed=False)
    check_exact_records(paths["cpl"], audit["records"])
    require(not any(row.get("state") == "pad_envelope_agrees" for row in audit["records"]))
    return dict(test_passed=True, fixture="Superior", parsed_cpl=count, bom_refs=len(refs),
                gerber_layers=len(board.layers), all_original_fields_equal=True,
                unconfirmed_frame_blocks_location=True, production_approved=False)

def release_smoke(gerber, bom, cpl, report, *, require_frozen=True, extra_check=None):
    target = Path(report)
    if target.suffix.lower() != ".json" or target.exists():
        return 1
    try:
        if require_frozen:
            require(sys.platform == "win32" and bool(getattr(sys, "frozen", False)))
        result = native_source_check(gerber, bom, cpl)
        if extra_check is not None:
            result.update(extra_check(gerber, bom, cpl))
        result.update(frozen=bool(getattr(sys, "frozen", False)))
        status = 0
    except Exception as exc:
        result = dict(test_passed=False, failure_type=type(exc).__name__, production_approved=False)
        status = 1
    try:
        with target.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2)
    except OSError:
        return 1
    return status

