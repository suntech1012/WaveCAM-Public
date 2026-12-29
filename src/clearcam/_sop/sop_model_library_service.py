"""Pinned, offline candidate selection for the default SOP workbench.

The signed STEP package is preferred; legacy GitLab category cache remains an
independent fallback. Neither availability nor a matching footprint proves
MPN identity, physical contact, orientation or production approval.
"""
from dataclasses import dataclass
from pathlib import Path
from .sop_model_registry import load_cache_index, lookup_cached, _safe_file, KICAD_LICENSE_SHA

ROOT=Path(__file__).resolve().parent
FOOTPRINT_ROOT=Path("E:/PCBA-SOP-ModelCache/kicad-10.0.4-full/footprints")

@dataclass(frozen=True)
class Profile:
    name:str
    index_path:Path
    index_sha256:str
    footprint_root:Path
    model_root:Path

PRIMARY=Profile("kicad-10.0.4-arch-signed-step",
    ROOT/"modeling/official-model-index-10.0.4-arch-signed-d73a14ac2e0f.json",
    "252bb665a2a5dfac83db83da3960c3ab5b7320c02e9627a20a4b61c5288d2981",
    FOOTPRINT_ROOT,
    Path("E:/PCBA-SOP-ModelCache/kicad-10.0.4-arch-official/extracted/usr/share/kicad/3dmodels"))
LEGACY=Profile("kicad-10.0.4-gitlab-categories",
    ROOT/"modeling/official-model-index-10.0.4-license-96f8fc3b4e97.json",
    "c0fe7b9ae51fd433360113d205db8570f278e626f8a0f7802d5ae8f62905a58b",
    FOOTPRINT_ROOT,Path("E:/PCBA-SOP-ModelCache/kicad-10.0.4-full/3dmodels"))

CLOUD=Profile("kicad-10.0.4-arch-signed-step-cloud",
    PRIMARY.index_path, PRIMARY.index_sha256,
    ROOT.parent/"public-models"/"KiCad-10.0.4-footprints",
    ROOT.parent/"public-models"/"KiCad-10.0.4-arch-signed")

def select_profile(profiles=None):
    """Validate independent pin and both real license files before use."""
    failed=[]
    for p in profiles if profiles is not None else (PRIMARY,CLOUD,LEGACY):
        try:
            x=load_cache_index(p.index_path,p.index_sha256)
            if x.get("version")!="10.0.4":raise ValueError("library version mismatch")
            _safe_file(p.footprint_root,"LICENSE.md",KICAD_LICENSE_SHA,65536)
            _safe_file(p.model_root,"LICENSE.md",x.get("model_license_sha256",KICAD_LICENSE_SHA),65536)
            return p,{"active":p.name,"index_sha256":p.index_sha256,"fallback":bool(failed),
                      "unavailable_profiles":failed,"available_footprints":x["counts"]["with_cached_model"],"production_approved":False}
        except (OSError,ValueError,KeyError,TypeError) as exc:
            failed.append({"profile":p.name,"reason":str(exc)})
    return None,{"active":None,"unavailable":True,"fallback":False,"unavailable_profiles":failed,"production_approved":False}

def row_exact_name(row,index):
    """An explicit, compatible source-qualified name only. A bare suffix may
    corroborate a qualified name, but never by itself identify a library.
    """
    b=row.get("bom") or {}
    c=row.get("cpl_records") or []
    if row.get("dnp") is True or row.get("fitted") is False:return None,"not_fitted"
    if not b or len(c)!=1:return None,"missing_or_multiple_sources"
    if any("conflict" in str(row.get(key,"")).lower() for key in ("status","upstream_status")) or "conflict" in str(b.get("state","")).lower():
        return None,"source_conflict"
    a,other=b.get("footprint"),c[0].get("footprint")
    if not isinstance(a,str) or not a or not isinstance(other,str) or not other:return None,"footprint_not_defined_in_both_sources"
    if ":" in a and ":" in other and a!=other:return None,"qualified_name_conflict"
    if a.rsplit(":",1)[-1]!=other.rsplit(":",1)[-1]:return None,"footprint_name_conflict"
    name=a if ":" in a else other
    if ":" not in name:return None,"ambiguous_or_unqualified_name"
    if name not in index["footprints"]:return None,"official_footprint_not_indexed"
    return name,None

def lookup_exact(index,name,footprint_root,model_root):
    """No fuzzy model selection, rehash both footprint and STEP on each query."""
    base={"footprint":name,"production_approved":False,"animation_allowed":False,
          "model_identity_verified":False}
    try:
        f=index["footprints"].get(name)
        if not f or name.count(":")!=1:return dict(base,status="missing",reason="unqualified_or_unknown_name",candidates=[])
        lib,short=name.split(":")
        if f["footprint_path"]!=f"{lib}.pretty/{short}.kicad_mod":raise ValueError("canonical footprint path conflict")
        _safe_file(footprint_root,f["footprint_path"],f["footprint_sha256"],2*1024*1024)
        got=lookup_cached(index,name,model_root)
        return dict(base,status=got["status"],mount=f["mount"],footprint_sha256=f["footprint_sha256"],
                    candidates=[a["asset"] for a in got["candidates"]],
                    reason=None if got["candidates"] else "model_absent_or_hash_unverified")
    except (OSError,ValueError,KeyError,TypeError):
        return dict(base,status="missing",reason="footprint_hash_or_path_unverified",candidates=[])

def exact_product_candidates(index,rows,footprint_root,model_root,limit=128):
    """Bounded candidate inventory for both SMT and DIP independent of pose.
    Repeated part packages are hashed once; each row still retains provenance.
    """
    if type(limit) is not int or not 1<=limit<=512:raise ValueError("candidate limit")
    results={};cache={};skipped={}
    for ref,row in sorted(rows.items()):
        name,reason=row_exact_name(row,index)
        if reason:
            skipped[ref]=reason;continue
        if name not in cache:
            if len(cache)>=limit:skipped[ref]="lookup_budget";continue
            cache[name]=lookup_exact(index,name,footprint_root,model_root)
        results[ref]=dict(cache[name])
    return {"scope":"source-qualified footprint candidates only; geometry, MPN and fit not approved",
            "queried_packages":len(cache),"candidate_refs":sum(x["status"]=="candidate" for x in results.values()),
            "rows":results,"skipped":skipped,"production_approved":False,"animation_allowed":False}
