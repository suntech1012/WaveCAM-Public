"""Read-only bridge from verified GenericImport to three-source anchor analysis.

No new Gerber parsing, CAD lookup, model fitting, or manufacturing approval.
Original source report and live board never mutated. All source bytes are
re-audited through the existing product bundle save/load boundary.
"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from .generic_import import GenericImport, SCHEMA, FRAME, save_product_bundle, load_product_bundle
from .sop_model_registry import digest, load_cache_index
from .sop_gerber_anchors import analyze, source_ids, SIDES, valid_sha, MAX_FLASHES


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def normalize_product(result, expected_product_sha256):
    """Return raw no-CAD normalized evidence bound to independently pinned input.

    A fresh board is reconstructed, not the caller's possibly mutable board.
    A loaded bundle or current original three files may be supplied. This does
    not silently accept the user frame, or use nominal envelope as a pose.
    """
    _require(isinstance(result, GenericImport), "GenericImport required")
    _require(valid_sha(expected_product_sha256) and digest(result.report) == expected_product_sha256,
             "stale or missing product report pin")
    _require(result.report.get("schema") == SCHEMA and result.report.get("bom_metadata_version") == 2,
             "unsupported product report schema")
    _require(result.report.get("production_approved") is False, "unsafe source report")
    with TemporaryDirectory(prefix="sop_anchor_verified_") as tmp:
        pack = Path(tmp) / "product.zip"
        save_product_bundle(result, pack)
        fresh = load_product_bundle(pack)
    r = fresh.report
    _require(digest(r) == expected_product_sha256, "source report changed")
    sources = deepcopy(r["sources"])
    _require(set(sources) == {"gerber","bom","cpl"} and
             all(valid_sha(v.get("sha256")) for v in sources.values()),
             "invalid three-source provenance")
    from ..direct_sources import connect_wavecam
    connect_wavecam()
    def plating(layer, flash):
        return r["geometry"]["drill_tools"][layer.name].get(str(flash.aperture.code))

    layers = []
    total = 0
    for l in fresh.board.layers:
        kind = l.kind
        _require(isinstance(kind,str), "unknown layer kind")
        flashes = []
        if kind in SIDES:
            total += len(l.flashes)
            _require(total <= MAX_FLASHES, "flash limit")
        for f in l.flashes if kind in SIDES else ():
            a = f.aperture
            flashes.append(dict(x=f.center.x,y=f.center.y,shape=a.shape,
                                dx=a.size_x,dy=a.size_y_or_x,
                                polarity=f.polarity,component_ref=f.component_ref,
                                pin_number=f.pin_number,pad_function=a.pad_function,
                                plated=plating(l,f) if SIDES[kind]=="drill" else None,
                                aperture_hole=a.hole,
                                slot=False))
        # Draws/regions remain explicit unmodeled source entities, never round
        # hole center approximations. Native parser owns their semantics.
        layers.append(dict(name=l.name,kind=kind,negative=l.negative,
                           flashes=flashes,flash_count_original=len(l.flashes),
                           draw_count=len(l.draws),region_count=len(l.regions)))
    rows = {}
    for ref, raw in r["rows"].items():
        _require(raw.get("production_approved") is False and raw.get("exact_3d_allowed") is False
                 and raw.get("pose") is None and raw.get("pin_map") is None,
                 "source contains unsupported placement approval")
        # The original upstream status/nominal-envelope candidate is retained
        # in the verified product report. It cannot enter raw anchor analysis
        # as inherited pose. Downgrade only this explicitly nominal status.
        row = dict(ref=raw["ref"],bom=deepcopy(raw.get("bom")),cpl_records=deepcopy(raw.get("cpl_records", [])),
                   status="unverified" if raw["status"]=="nominal_envelope_only" else raw["status"],
                   upstream_status=raw["status"],dnp=raw.get("dnp"),fitted=raw.get("fitted"),
                   production_approved=False,exact_3d_allowed=False)
        rows[ref] = row
    geometry=deepcopy(r["geometry"])
    geometry["upstream_product_sha256"]=expected_product_sha256
    geometry["upstream_cpl_unit"]=r["unit"]
    geometry["normalized_coordinate_unit"]="mm"
    geometry["same_revision_asserted"]=r["same_revision_asserted"]
    geometry["upstream_scope_confirmed"]=r["scope_confirmed_by_operator"]
    geometry["upstream_frame_asserted"]=r["frame_asserted"]
    geometry["declared_revision"]=r["declared_revision"]
    data=dict(source_scope="verified local product snapshot; no CAD; raw X2 and parsed millimetres",
              source_hashes=sources,geometry=geometry,layers=layers,rows=rows,
              gerber_scope=r.get("gerber_scope"),cpl_scope=r.get("cpl_scope"))
    return data


def declared_single_frame(data, *, claim):
    """Convert an already explicit GenericImport one-board frame declaration.

    This helper cannot create an operator assertion. A caller must use
    test_hypothesis for synthetic/public tests. The bridge never selects
    this path by default; unknown or panel frames stay blocked.
    """
    g=data["geometry"]
    _require(claim in {"user_asserted","test_hypothesis"},"claim required")
    _require(data.get("gerber_scope")=="single" and data.get("cpl_scope")=="single",
             "single board frame required")
    _require(g.get("upstream_scope_confirmed") is True
             and g.get("same_revision_asserted") is True
             and g.get("upstream_frame_asserted")==FRAME,
             "explicit same-revision and frame assertion required")
    return dict(claim=claim,gerber_scope="single",cpl_scope="single",
                source_sha256=source_ids(data),input_sha256=digest(data),
                revision=g.get("source_revision") or g.get("declared_revision") or None,
                same_revision=True,origin_known=True,side_known=True,rotation_known=True,
                convention="mm_top_xy_ccw_from_+X",
                transform={"rotation_deg":0,"mirror_y":False,"translation_mm":[0,0]})


def analyze_product(result, expected_product_sha256, index_path, expected_index_sha256, *, frame=None):
    """Default read-only analysis; caller may pass an independently bound frame.

    Returns upstream, normalized and catalog digests alongside analysis. No
    automatic deployment, source revision promotion, or physical fit claim.
    """
    data=normalize_product(result,expected_product_sha256)
    index=load_cache_index(index_path,expected_index_sha256)
    out=analyze(data,index,frame=frame)
    return dict(schema="pcba-sop/gerber-anchor-bridge/1",
                upstream_product_sha256=expected_product_sha256,
                normalized_sha256=digest(data),official_index_sha256=expected_index_sha256,
                source_sha256=source_ids(data),analysis=out,production_approved=False)
