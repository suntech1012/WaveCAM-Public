"""Offline source-backed SOP model registry. Models are candidates, not production approval.

No network, CAD search, model generation or exact MPN inference. Source assets
remain in existing local libraries; immutable catalogs pin complete manifests.
Only an independently pinned *board-specific* full-sweep proof can promote a
model from candidate to design_reference_only.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from math import isfinite, hypot, cos, sin, radians
import json
import re
import os
import copy

SCHEMA="pcba-sop/model-registry/1"
PROOF_SCHEMA="pcba-sop/model-sweep-proof/1"
STATES={"standard_reference","static_blocked","candidate_unverified"}
TOL_MM=.002
MIN_RADIAL_SHRINK=.025
OFFICIAL=("https://gitlab.com/kicad/libraries/","https://gitlab.com/api/v4/projects/kicad%2Flibraries%2Fkicad-packages3D/repository/files/")
MAX_ASSET=64*1024*1024
KICAD_LICENSE_SHA="45d2bce75e5a4208f5afb01b8fb2c406e700371c4fe2b5f5cd5c443d46db4d8f"


def _require(ok,message):
    if not ok:raise ValueError(message)


def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf8")


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def _hex(x):
    return isinstance(x,str) and bool(re.fullmatch("[0-9a-f]{64}",x))


def _num(x):
    return type(x) in (int,float) and isfinite(x) and abs(x)<=100000


def _xy(x):
    return isinstance(x,(list,tuple)) and len(x)==2 and all(map(_num,x))


def _safe_file(root,name,expected=None,limit=MAX_ASSET):
    root=Path(root).absolute()
    rel=PurePosixPath(name)
    _require(not rel.is_absolute() and rel.parts and not any(s in (".","..") or any(c in s for c in ':\\<>|?*"') or s.endswith(("."," ")) for s in rel.parts),"unsafe path")
    p=root.joinpath(*rel.parts)
    _require(not str(root).startswith(("\\\\","//")) and p.is_file(),"local source unavailable")
    _require(not any(a.is_symlink() or (hasattr(a,"is_junction") and a.is_junction()) for a in (p,*p.parents)),"linked source")
    _require(p.resolve()==p and 0<p.stat().st_size<=limit and p.stat().st_nlink==1,"source size/link")
    data=p.read_bytes()
    if expected is not None:_require(_hex(expected) and sha256(data).hexdigest()==expected,"source SHA mismatch")
    return data


@dataclass(frozen=True)
class Registry:
    _canonical:bytes
    root:Path
    sha256:str
    @property
    def entries(self):
        return json.loads(self._canonical)["models"]


def load_catalog(path,expected_sha256,asset_root):
    """expected_sha256 is an independently saved trust pin, never the catalog field."""
    p=Path(path).absolute()
    raw=_safe_file(p.parent,p.name,expected_sha256,16*1024*1024)
    data=json.loads(raw)
    _require(data["schema"]==SCHEMA and data["production_approved"] is False,"unknown catalog or approval")
    models=data["models"];_require(isinstance(models,list) and len(models)<=100000,"catalog overflow")
    ids=set()
    for e in models:
        _require(e["id"] not in ids and e["state"] in STATES and e["production_approved"] is False,"duplicate/unsafe model")
        ids.add(e["id"])
        _require(e["unit"]=="mm" and e["footprints"] and all(isinstance(x,str) and len(x)<=300 for x in e["footprints"]),"unknown model units or footprint")
        _require(e["source"]["url"].startswith(OFFICIAL) and e["license"]["spdx"]=="CC-BY-SA-4.0" and e["license"]["electronic_design_exception"] is True,"unverified origin/license")
        # Required immutable source, original license, provenance and optional mesh/measurement proofs.
        for key in ("source","license","manifest","measurement","mesh","failure_evidence"):
            asset=e.get(key)
            if asset:_safe_file(asset_root,asset["path"],asset["sha256"])
        for alias in e.get("source_aliases",[]):
            for key in ("source","license","manifest"):
                asset=alias.get(key)
                if asset:_safe_file(asset_root,asset["path"],asset["sha256"])
        geo=e.get("mechanical")
        if geo:
            _require(geo["seat_z_mm"]==0 and all(_xy(s["local_xy_mm"]) and isinstance(s["pin"],str) for s in geo["pin_sites"]),"unknown geometry")
            _require(len({tuple(s["local_xy_mm"]) for s in geo["pin_sites"]})==len(geo["pin_sites"]),"duplicate physical terminal")
    objects=data.get("content_assets",{})
    _require(set(objects)=={e["source"]["sha256"] for e in models},"asset index mismatch")
    for key,obj in objects.items():
        _require(obj["sha256"]==key and obj["primary"]["sha256"]==key,"content SHA conflict")
        for alias in obj["sources"]:
            _require(alias["source"]["sha256"]==key,"nonidentical asset alias")
    return Registry(canonical(data),Path(asset_root).absolute(),expected_sha256)


def rank_candidates(entries, requested_version=None):
    """Order, never auto-approve: provenance verified by load; geometry/mesh
    completeness; exact requested library version; then source size.
    Same footprint or close dimensions are NOT a deduplication proof.
    """
    def score(e):
        state={"standard_reference":0,"static_blocked":1,"candidate_unverified":2}[e["state"]]
        return (state,e["source"]["version"]!=requested_version if requested_version else False,not bool(e.get("mechanical")),not bool(e.get("mesh")),
                e["source"].get("bytes",MAX_ASSET),e["id"])
    return sorted(entries,key=score)


def dedup_entries(entries):
    """Byte-identical asset storage index, immutable originals. Semantic
    conflicts remain separate candidates; identical evidence may share aliases.
    """
    groups={}
    objects={}
    for item in entries:
        e=copy.deepcopy(item);key=e["source"]["sha256"]
        _require(_hex(key),"invalid model asset hash")
        obj=objects.setdefault(key,{"sha256":key,"primary":e["source"],"sources":[]})
        alias={k:e.get(k) for k in ("source","license","manifest")}
        if alias not in obj["sources"]:obj["sources"].append(alias)
        semantic=digest({k:e.get(k) for k in ("mount","state","mechanical","mesh","failure_evidence")})
        group=groups.get((key,semantic))
        if group is None:
            e["source_aliases"]=[alias];groups[(key,semantic)]=e
        else:
            group["footprints"]=sorted(set(group["footprints"])|set(e["footprints"]))
            if alias not in group["source_aliases"]:group["source_aliases"].append(alias)
    return list(groups.values()),objects


def write_catalog(data,path):
    """Content-addressed snapshot; caller retains returned hash independently."""
    raw=canonical(data)
    p=Path(path)
    with p.open("xb") as f:f.write(raw)
    return sha256(raw).hexdigest()


def convert_local_xy(point,anchor,angle,side):
    _require(_xy(point) and _xy(anchor) and _num(angle) and side in {"top","bottom"},"unknown transform")
    x,y=point
    if side=="bottom":y=-y
    a=radians(angle)
    return [anchor[0]+cos(a)*x-sin(a)*y,anchor[1]+sin(a)*x+cos(a)*y]


def evidence_binding(board,part):
    """Independent verifier pins the full payload, including raw source hashes."""
    return digest({"board":board,"part":part})


def proof_binding(model,board,part):
    """Binds validation to exact model bytes, exact board-evidence and physical holes."""
    assets={k:model[k]["sha256"] for k in ("source","license","manifest","measurement","mesh") if model.get(k)}
    return digest({"model_id":model["id"],"assets":assets,"board_part":evidence_binding(board,part)})


def evaluate_match(registry,board,part,*,evidence_sha256=None,proof=None,proof_sha256=None):
    """Pure review result, never production approval.

    Caller may provide independent evidence/proof pins from the validated
    importer/geometry auditor. Never use a hash supplied by an editable user
    report as that independent pin. Without both, a model cannot advance past
    candidate/static. No native CAD required to list candidate models.
    """
    result={"ref":part.get("ref"),"status":"missing","model_id":None,"candidate_ids":[],"production_approved":False,
            "animation_allowed":False,"exact_mpn_verified":False,"physical_fit_verified":False,"blockers":[]}
    footprint=part.get("footprint")
    if part.get("dnp") is True or part.get("conflict") is True:
        result["blockers"].append("DNP_or_conflicting_source");return result
    if part.get("mount")!="DIP" or not isinstance(footprint,str) or not footprint:
        result["blockers"].append("explicit_DIP_footprint_required");return result
    entries=[e for e in registry.entries if e["mount"]=="DIP" and footprint in e["footprints"]]
    entries=rank_candidates(entries,part.get("library_version"))
    result["candidate_ids"]=[e["id"] for e in entries]
    if not entries:
        result["blockers"].append("no_exact_official_footprint");return result
    if len(entries)!=1:
        result["status"]="candidate";result["blockers"].append("ambiguous_model_version");return result
    m=entries[0];result["model_id"]=m["id"];result["catalog_state"]=m["state"]
    try:
        for key in ("source","license","manifest","measurement","mesh","failure_evidence"):
            asset=m.get(key)
            if asset:_safe_file(registry.root,asset["path"],asset["sha256"])
    except (ValueError,OSError):
        result["blockers"].append("model_source_changed_since_catalog_load");return result
    # Only a verified exact footprint permits listing this specific model, not MPN.
    result["status"]="static_blocked" if m["state"]=="static_blocked" else "candidate"
    result["display_mesh"]=copy.deepcopy(m.get("mesh"))
    if not m.get("mechanical"):
        result["blockers"].append("model_terminal_geometry_unverified");return result
    if not evidence_sha256 or evidence_sha256!=evidence_binding(board,part):
        result["blockers"].append("independent_board_evidence_pin_missing_or_changed");return result
    sources=board.get("source_sha256",{})
    if set(sources)!={"gerber","bom","cpl"} or not all(map(_hex,sources.values())) or board.get("frame_verified") is not True:
        result["blockers"].append("three_sources_or_frame_unverified");return result
    if board.get("gerber_scope")=="panel" and board.get("cpl_scope")=="single" and board.get("panel_transform_verified") is not True:
        result["blockers"].append("panel_instance_transform_unverified");return result
    if not _num(board.get("thickness_mm")) or board["thickness_mm"]<=0:
        result["blockers"].append("board_thickness_unknown");return result
    pose=part.get("pose") or {}
    if pose.get("origin")!="mechanical_anchor" or pose.get("verified") is not True or not _xy(pose.get("anchor_xy_mm")) or not _num(pose.get("angle_deg")) or pose.get("side") not in {"top","bottom"}:
        result["blockers"].append("mechanical_anchor_or_angle_unverified");return result
    holes=part.get("holes") or []
    pins=m["mechanical"]["pin_sites"]
    if len(holes)!=len(pins) or len({str(h.get("physical_id")) for h in holes})!=len(holes) or any(h.get("physical_id") is None for h in holes):
        result["blockers"].append("physical_hole_count_or_id_conflict");return result
    used=set();mapping=[]
    for pin in pins:
        target=convert_local_xy(pin["local_xy_mm"],pose["anchor_xy_mm"],pose["angle_deg"],pose["side"])
        hits=[h for h in holes if h.get("pin")==pin["pin"] and _xy(h.get("pad_xy_mm")) and hypot(target[0]-h["pad_xy_mm"][0],target[1]-h["pad_xy_mm"][1])<=TOL_MM]
        if len(hits)!=1:
            result["blockers"].append("model_pad_identity_or_position_mismatch");return result
        h=hits[0];hid=str(h["physical_id"])
        if hid in used or h.get("plated") is not True or not _xy(h.get("drill_xy_mm")) or not _num(h.get("diameter_mm")) or h["diameter_mm"]<=0:
            result["blockers"].append("ambiguous_or_unverified_plated_hole");return result
        if hypot(h["pad_xy_mm"][0]-h["drill_xy_mm"][0],h["pad_xy_mm"][1]-h["drill_xy_mm"][1])>TOL_MM:
            result["blockers"].append("pad_drill_center_conflict");return result
        used.add(hid);mapping.append({"pin":pin["pin"],"physical_id":h["physical_id"],"model_xy_mm":target,"drill_xy_mm":h["drill_xy_mm"],"diameter_mm":h["diameter_mm"]})
    result["physical_pin_mapping"]=mapping
    result["proof_binding"]=proof_binding(m,board,part)
    if not proof or not proof_sha256 or proof_sha256!=digest(proof) or proof.get("schema")!=PROOF_SCHEMA or proof.get("binding")!=result["proof_binding"]:
        result["blockers"].append("new_board_full_sweep_proof_required");return result
    if proof.get("scope")!="independent_design_only" or proof.get("production_approved") is not False or proof.get("complete_below_seat") is not True or proof.get("normal_swept_path") is not True or not _num(proof.get("radial_shrink_mm")) or proof["radial_shrink_mm"]<MIN_RADIAL_SHRINK:
        result["blockers"].append("full_sweep_or_conservative_margin_missing");return result
    dims=("nominal_outside_mm3","conservative_outside_mm3")
    if not all(_num(proof.get(k)) and proof[k]>=0 for k in dims):
        result["blockers"].append("invalid_brep_evidence");return result
    if proof.get("engine") not in {"FreeCAD/Part/OCC","FreeCAD/OCC"} or proof.get("unique_pin_map_verified") is not True:
        result["blockers"].append("unverified_geom_engine_or_pin_map");return result
    if any(proof[k]>0 for k in dims) or proof.get("nominal_passed") is not True or proof.get("conservative_passed") is not True:
        result["status"]="static_blocked";result["blockers"].append("complete_sweep_outside_hole");return result
    if not m.get("mesh") or not m["mesh"].get("sha256"):
        result["blockers"].append("no_verified_reference_mesh");return result
    result["status"]="design_reference_only"
    result["animation_allowed"]=True # only same binding, nominal visual demo
    return result


def plan_official_footprint(footprint,tag):
    """Resolve first to public official footprint, not a guessed STEP."""
    _require(re.fullmatch(r"\d+\.\d+\.\d+",tag) is not None,"fixed point-release tag required")
    _require(re.fullmatch(r"[A-Za-z0-9_+.-]+:[A-Za-z0-9_+.,-]+",footprint) is not None,"explicit KiCad library:footprint required")
    import urllib.parse
    lib,stem=footprint.split(":")
    path=f"{lib}.pretty/{stem}.kicad_mod"
    return {"repo":"kicad-footprints","tag":tag,"path":path,
            "url":f"https://gitlab.com/api/v4/projects/kicad%2Flibraries%2Fkicad-footprints/repository/files/{urllib.parse.quote(path,safe='')}?ref={tag}"}


def official_model_refs(footprint_text,tag):
    """Extract only explicit official KiCad variable-rooted model references.
    Unknown/custom/multiple paths remain candidates. Never expand variables or
    fetch third party models; path does not prove source/version or fit.
    """
    _require(re.fullmatch(r"\d+\.\d+\.\d+",tag) is not None,"fixed point release required")
    _require(len(footprint_text)<=2*1024*1024,"footprint too large")
    import urllib.parse
    refs=[]
    for p in re.findall(r'\(model\s+"([^"]+)"',footprint_text):
        match=re.fullmatch(r"\$\{KICAD\d*_3DMODEL_DIR\}/([A-Za-z0-9_.+,-]+\.3dshapes/[A-Za-z0-9_.+,-]+\.(?:step|stp|wrl))",p)
        if not match:continue
        rel=match[1]
        refs.append({"path":rel,"tag":tag,"status":"candidate_unverified",
                     "url":f"https://gitlab.com/api/v4/projects/kicad%2Flibraries%2Fkicad-packages3D/repository/files/{urllib.parse.quote(rel,safe='')}?ref={tag}"})
    return refs


def index_open_library(footprint_root,footprint_inventory,footprint_pin,*,model_root=None,model_inventory=None,model_pin=None):
    """Read official downloaded inventory from coordinator; verify each actual
    footprint before interpreting its declared model path. No network.
    The independent inventory pin is mandatory. A model file is rehashed on
    demand in lookup_cached(), not when enumerating many GB of assets.
    """
    def manifest(file,pin):
        p=Path(file).absolute()
        raw=_safe_file(p.parent,p.name,pin,64*1024*1024)
        m=json.loads(raw)
        _require(m["schema"]=="pcba-sop/open-model-inventory/1" and
                 m["source"]=="KiCad official GitLab archive" and
                 re.fullmatch(r"\d+\.\d+\.\d+",m["version"]) and
                 re.fullmatch(r"[0-9a-f]{40}",m["commit"]) and _hex(m["archive_sha256"]) and
                 len(m["files"])<=300000,"invalid official cache inventory")
        return m
    fp=manifest(footprint_inventory,footprint_pin)
    models=manifest(model_inventory,model_pin) if model_inventory else None
    _require(models is None or model_root is not None,"missing model cache root")
    _require(models is None or models["version"]==fp["version"],"different point release")
    available={}
    content={}
    for row in models["files"] if models else ():
        rel=PurePosixPath(row["path"])
        if rel.suffix.lower() not in {".step",".stp",".wrl"}:continue
        _require(not rel.is_absolute() and ".." not in rel.parts and _hex(row["sha256"]) and 0<row["bytes"]<=MAX_ASSET,
                 "invalid model inventory asset")
        _require(rel.as_posix() not in available,"duplicate inventory path")
        available[rel.as_posix()]=row
        content.setdefault(row["sha256"],[]).append(rel.as_posix())
    indexed={};counts={"footprints":0,"with_official_model_ref":0,"with_cached_model":0,"DIP":0,"DIP_cached":0}
    for row in fp["files"]:
        rel=PurePosixPath(row["path"])
        if rel.suffix!=".kicad_mod":continue
        _require(len(rel.parts)==2 and rel.parent.name.endswith(".pretty"),"bad footprint inventory path")
        text=_safe_file(footprint_root,rel.as_posix(),row["sha256"],2*1024*1024).decode("utf8")
        name=rel.parent.name.removesuffix(".pretty")+":"+rel.stem
        _require(name not in indexed,"duplicate footprint")
        mount="DIP" if re.search(r"\(attr\s+[^)]*\bthrough_hole\b",text) else "SMT" if re.search(r"\(attr\s+[^)]*\bsmd\b",text) else "unknown"
        refs=official_model_refs(text,fp["version"])
        matched=[]
        for r in refs:
            row2=available.get(r["path"])
            if row2:
                r["asset"]={"path":row2["path"],"sha256":row2["sha256"],"bytes":row2["bytes"],"content_aliases":content[row2["sha256"]]}
            matched.append(r)
        counts["footprints"]+=1
        if mount=="DIP":counts["DIP"]+=1
        if refs:counts["with_official_model_ref"]+=1
        if any("asset" in r for r in matched):
            counts["with_cached_model"]+=1
            if mount=="DIP":counts["DIP_cached"]+=1
        indexed[name]={"footprint_path":rel.as_posix(),"footprint_sha256":row["sha256"],"mount":mount,"declared_candidates":matched}
    return {"schema":"pcba-sop/official-cache-index/1","version":fp["version"],"footprint_commit":fp["commit"],
            "footprint_inventory_sha256":footprint_pin,"model_inventory_sha256":model_pin,
            "model_commit":models["commit"] if models else None,"footprint_license":fp["license"],"model_license":models["license"] if models else None,"counts":{**counts,"model_files":len(available),"unique_model_content":len(content)},
            "models_by_sha256":content,"footprints":indexed,"production_approved":False}


def lookup_cached(index,footprint,model_root):
    """Same explicit library-qualified footprint, only official declarations,
    verify candidate bytes before returning. STEP preferred over WRL for BRep
    audit; no automatic replacement of close shapes or variant normalization.
    """
    data=index["footprints"].get(footprint)
    if not data:return {"status":"missing","candidates":[],"production_approved":False}
    verified=[]
    try:_safe_file(model_root,"LICENSE.md",index.get("model_license_sha256",KICAD_LICENSE_SHA),64*1024)
    except (ValueError,OSError):
        return {"status":"missing","candidates":[],"production_approved":False,"animation_allowed":False,"blockers":["library_license_unverified"]}
    for r in data["declared_candidates"]:
        if not r.get("asset"):continue
        a=r["asset"]
        try:_safe_file(model_root,a["path"],a["sha256"])
        except (ValueError,OSError):continue
        verified.append(r)
    # Exact byte duplicate aliases are represented by one stored candidate.
    dedup={}
    for r in verified:
        sha=r["asset"]["sha256"];dedup.setdefault(sha,r)
    rows=sorted(dedup.values(),key=lambda r:(not r["asset"]["path"].lower().endswith((".step",".stp")),
                                            r["asset"]["bytes"],r["asset"]["path"]))
    return {"status":"candidate" if rows else "missing","candidates":rows,"mount":data["mount"],
            "production_approved":False,"animation_allowed":False}


def load_cache_index(path,expected_sha256):
    """Independently pin persisted cache index before use."""
    p=Path(path).absolute()
    data=json.loads(_safe_file(p.parent,p.name,expected_sha256,64*1024*1024))
    _require(data["schema"]=="pcba-sop/official-cache-index/1" and data["production_approved"] is False,"invalid cache index")
    return data


def bind_cache_inventory(footprint_index,model_inventory,model_pin):
    """Incrementally attach downloaded official category archives to the
    previously validated footprint index, without reparsing 15k footprints.
    Only completed category records participate. Incomplete library remains
    explicitly incomplete. Source bytes rehashed on-demand by lookup_cached.
    """
    _require(footprint_index.get("schema")=="pcba-sop/official-cache-index/1" and
             footprint_index.get("production_approved") is False,"invalid footprint index")
    p=Path(model_inventory).absolute()
    m=json.loads(_safe_file(p.parent,p.name,model_pin,64*1024*1024))
    _require(m["schema"]=="pcba-sop/open-model-inventory/1" and
             m["source"] in {"KiCad official GitLab archive","KiCad official GitLab category archives"} and
             m["version"]==footprint_index["version"] and re.fullmatch(r"[0-9a-f]{40}",m["commit"]) and
             len(m["files"])<=300000,"invalid model inventory")
    cats=None
    if m["source"].endswith("category archives"):
        cats=set()
        for row in m["categories"]:
            _require(_hex(row["archive_sha256"]) and row["category"] not in cats and
                     row["archive_url"].startswith("https://gitlab.com/api/v4/projects/21604637/repository/archive.tar.gz?"),"unverified category archive")
            cats.add(row["category"])
    else:_require(_hex(m["archive_sha256"]),"invalid full archive hash")
    available={};content={}
    for row in m["files"]:
        rel=PurePosixPath(row["path"])
        if rel.suffix.lower() not in {".step",".stp",".wrl"}:continue
        _require(len(rel.parts)==2 and not rel.is_absolute() and ".." not in rel.parts and
                 (cats is None or rel.parts[0] in cats) and _hex(row["sha256"]) and
                 0<row["bytes"]<=MAX_ASSET,"unverified category/model path")
        key=rel.as_posix();_require(key not in available,"duplicate model path")
        available[key]=row;content.setdefault(row["sha256"],[]).append(key)
    result=copy.deepcopy(footprint_index)
    cached=dip_cached=0
    for fp in result["footprints"].values():
        for r in fp["declared_candidates"]:
            r.pop("asset",None)
            row=available.get(r["path"])
            if row:r["asset"]={"path":row["path"],"sha256":row["sha256"],"bytes":row["bytes"],"content_aliases":content[row["sha256"]]}
        if any(r.get("asset") for r in fp["declared_candidates"]):
            cached+=1;dip_cached+=int(fp["mount"]=="DIP")
    result.update(model_inventory_sha256=model_pin,model_commit=m["commit"],model_license=m["license"],
                  complete=m.get("complete",True),model_license_sha256=KICAD_LICENSE_SHA,models_by_sha256=content)
    result["counts"].update(with_cached_model=cached,DIP_cached=dip_cached,model_files=len(available),unique_model_content=len(content))
    return result


def lookup_combined(registry,index,footprint,model_root):
    """Curated verified source entries first; exact SHA dedup with official
    cache aliases. Distinct contents or evidence conflicts remain candidates.
    """
    curated=[]
    for e in rank_candidates([x for x in registry.entries if footprint in x["footprints"]]):
        try:_safe_file(registry.root,e["source"]["path"],e["source"]["sha256"])
        except (OSError,ValueError):continue
        curated.append(e)
    cached=lookup_cached(index,footprint,model_root)["candidates"]
    by_hash={}
    for e in curated:
        sha=e["source"]["sha256"];by_hash.setdefault(sha,{"sha256":sha,"curated":[],"official_cache":[]})["curated"].append(e)
    for a in cached:
        sha=a["asset"]["sha256"];by_hash.setdefault(sha,{"sha256":sha,"curated":[],"official_cache":[]})["official_cache"].append(a)
    return {"status":"candidate" if by_hash else "missing","candidates":list(by_hash.values()),
            "production_approved":False,"animation_allowed":False}


def compare_substitute_candidates(a,b,proof=None,proof_pin=None):
    """Similar model bytes are never merged. Only independently pinned
    explicit geometry comparison can label different assets as potential
    substitutes; this does NOT authorize use on any actual board.
    """
    sa,sb=a["source"]["sha256"],b["source"]["sha256"]
    if sa==sb:return "identical_bytes"
    if a.get("mount")!=b.get("mount") or not a.get("mechanical") or not b.get("mechanical"):
        return "unproven"
    ma,mb=a["mechanical"],b["mechanical"]
    if len(ma["pin_sites"])!=len(mb["pin_sites"]) or ma["seat_z_mm"]!=mb["seat_z_mm"]:
        return "different_geometry"
    # Even equal nominal centers or dimensions do not prove complete lead
    # and body shapes; accept only a separate trusted numerical comparison.
    if not proof or not proof_pin or proof_pin!=digest(proof) or proof.get("models")!=sorted([sa,sb]):
        return "unproven"
    if proof.get("scope")!="independent_design_geometry_only" or proof.get("production_approved") is not False:
        return "unproven"
    required=("body_geometry_checked","complete_leads_checked","physical_pin_map_checked","seat_and_anchor_checked","orientation_checked")
    if not all(proof.get(k) is True for k in required):return "unproven"
    tol=proof.get("max_difference_mm")
    if not _num(tol) or not 0<=tol<=TOL_MM:return "different_geometry"
    return "potential_substitutes_never_merged"
