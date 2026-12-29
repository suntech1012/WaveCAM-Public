"""Independent local three-source candidate analysis. Not a renderer or approval."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import zipfile
from .generic_import import save_product_bundle
from .sop_gerber_anchor_bridge import normalize_product
from .sop_model_library_service import select_profile
from .sop_universal_model_match import Library, analyze, digest, DENIED

def _require(ok, reason):
    if not ok:
        raise ValueError(reason)

def _flat(name):
    _require(isinstance(name, str) and bool(name) and name not in {".",".."}
             and not name.endswith((".", " ")) and not any(c in name for c in ':\\/<>|?"*')
             and not getattr(os.path, "isreserved",lambda x:False)(name), "unsupported_source_basename")
    return name

@contextmanager
def _materialized_sources(result, data):
    """Only the already re-audited product's explicitly pinned original bytes.
    The independent matcher v1 intentionally accepts flat Gerber directories.
    A nested directory or basename collision cannot be renamed to force a match.
    """
    sources=data["source_hashes"]
    names=[_flat(sources[k]["file"]) for k in ("gerber","bom","cpl")]
    _require(len(set(n.casefold() for n in names))==3, "source_basename_collision")
    with TemporaryDirectory(prefix="sop_universal_verified_") as temp:
        parent=Path(temp); pack=parent/"product.zip"; root=parent/"original"
        root.mkdir()
        save_product_bundle(result,pack)
        with zipfile.ZipFile(pack) as archive:
            entries=archive.infolist()
            mapinfo={e.filename:e for e in entries}
            _require(len(entries)==len(mapinfo), "duplicate_bundle_member")
            expected={"manifest.json"}
            for key,rec in sources.items():
                filename=_flat(rec["file"])
                members=rec.get("members")
                if members is not None:
                    _require(key=="gerber" and 0<len(members)<=1024,"unsupported_directory")
                    folder=root/filename;folder.mkdir()
                    items=[(_flat(m["name"]), m,folder) for m in members]
                    _require(len({n.casefold() for n,_,_ in items})==len(items),"duplicate_directory_member")
                else:items=[(filename,rec,root)]
                for name, pin,folder in items:
                    full=f"{key}/{name}"; expected.add(full)
                    info=mapinfo.get(full)
                    _require(info is not None and 0<pin["bytes"]<=256*1024*1024
                             and info.file_size==pin["bytes"], "source_member_size")
                    blob=archive.read(info)
                    _require(len(blob)==pin["bytes"] and sha256(blob).hexdigest()==pin["sha256"], "source_member_pin")
                    with (folder/name).open("xb") as target:target.write(blob)
            _require(set(mapinfo)==expected,"unexpected_source_member")
        yield root

def analyze_product_candidates(result, expected_product_sha256, *, profiles=None):
    """Sources are reparsed and hashed; optional verified profile is local-only.
    Non-available library is explicit; no source/placement state is mutated.
    The result is diagnostic evidence; even unique candidate is not auto display.
    """
    data=normalize_product(result, expected_product_sha256)
    profile, availability=select_profile(profiles)
    base={"schema":"pcba-sop/universal-model-bridge/1",
          "upstream_product_sha256":expected_product_sha256,
          "normalized_sha256":digest(data),
          "availability":availability,
          "analysis":None, **DENIED}
    if profile is None:return base
    library=Library(profile.index_path,profile.index_sha256,profile.footprint_root,profile.model_root)
    with _materialized_sources(result,data) as root:
        report=analyze(data,library,source_root=root,expected_digest=base["normalized_sha256"],check_csv=False)
    _require(report["product_sha256"]==expected_product_sha256 and all(report[k] is False for k in DENIED),
             "unsafe_match_report")
    return dict(base,analysis=report)
