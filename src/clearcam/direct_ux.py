"""Narrowly scoped opt-in proof for Winbond UX package.
Return engineering-only evidence and actual unedited library mesh, not an
insertion, fit, substitution or production decision. No board-specific refs
or hardcoded world locations. Call only after normal product/board checks.
"""
import csv
from hashlib import sha256
from io import StringIO
from math import dist,isfinite
from pathlib import Path
import re

from shapely.geometry import Polygon,box,Point
from .direct_contacts import _copper,pad_shapes,EPS
from .direct_step import mesh_step
from .viewer3d_assembly import need
from .direct_rc import DENIED

PART="W25Q16JVUXIQ"
SKU="C2843335"
CATEGORY="NAMED_USON_STATIC"
DOCUMENT="https://akizukidenshi.com/goodsaffix/w25q16jv.pdf"
DOCUMENT_SHA="ac58e0c74fc308fe9c0938697787cdbcad1e3e40257aace490c5adf414f65030"
FP="Package_SON:Winbond_USON-8-1EP_3x2mm_P0.5mm_EP0.2x1.6mm"
FP_PATH="Package_SON.pretty/Winbond_USON-8-1EP_3x2mm_P0.5mm_EP0.2x1.6mm.kicad_mod"
FP_SHA="8610faf967461278eea3a5fba2f7e7adbc2e7199a7a5cc9a331ae05d8712e367"
STEP_PATH="Package_SON.3dshapes/Winbond_USON-8-1EP_3x2mm_P0.5mm_EP0.2x1.6mm.step"
STEP_SHA="a661d4f73911602c49ec0dbe79117eabfd4084bafc87c10d9a35acb96c4cf253"
INDEX_SHA="252bb665a2a5dfac83db83da3960c3ab5b7320c02e9627a20a4b61c5288d2981"
# Native top marking observed independently in this exact STEP revision.
MARKER=(-1.15,.65)
PINS=[str(i) for i in range(1,10)]
RANGES=((2.9,3.1),(1.9,2.1),(.50,.60))

def _raw_table(data,header):
    need(type(data) is bytes and 0<len(data)<=8<<20,"Unsupported source table")
    rows=list(csv.reader(StringIO(data.decode("utf-8-sig"),newline=""),strict=True))
    need(1<len(rows)<=30001 and rows[0]==header and all(len(r)==len(header) for r in rows),
         "Unsupported explicit source schema or additional fields")
    return rows

def identity(ref,row,upstream,report,raw,frame):
    need(re.fullmatch(r"U[1-9][0-9]*",ref) and upstream["ref"]==ref,
         "Unsupported or conflicting designator")
    need(report["same_revision_asserted"] is True and frame["numeric_consensus_passed"] is True
         and frame["scope_confirmed"] is True and not frame["blockers"]
         and frame["accepted_transform"]==dict(rotation_deg=0.,mirror_y=False,translation_mm=[0.,0.]),
         "Board sources are not in a uniquely verified common frame")
    for k in ("gerber","bom","cpl"):
        data=raw[k];pin=report["sources"][k]
        need(type(data) is bytes and len(data)==pin["bytes"] and sha256(data).hexdigest()==pin["sha256"],
             "Source bytes changed since review")
    need(row["denominator_eligible"] is True and not row["excluded"] and not row["ranked"]
         and not row["unavailable_or_rejected"] and row["lookup"]=="UNRESOLVED"
         and row["lookup_blockers"]==["no_supported_identity_or_mechanics"]
         and row["pose"]["status"]=="BLOCKED"
         and set(row["pose"]["blockers"])=={"no_static_candidate","no_supported_identity_or_mechanics"},
         "Not the single unresolved named-package case")
    need(all(row[k] is False for k in ("production_approved","assembly_approved","animation_allowed",
          "manufacturing_allowed","automatic_on_board_display","physical_fit_verified",
          "exact_placement_allowed","substitutable")), "Unexpected upstream approval")
    need(upstream["dnp"] is False and upstream["fitted"] is not False
         and upstream["status"]=="unverified" and upstream["production_approved"] is False
         and len(upstream["cpl_records"])==1, "Source identity is duplicated or not eligible")
    b,c=upstream["bom"],upstream["cpl_records"][0]
    need(b["state"]=="unknown" and len(b["source_rows"])==len(b["source_records"])==1
         and b["value"]==PART and b["sku"]==SKU and b["mpn"] in (None,PART)
         and b.get("brand") in (None,"Winbond") and b["footprint"] in (None,PART),
         "Exact manufacturer identity not proved by the original BOM")
    need(c["ref"]==ref and c["dnp"] is False and not c["issue"] and c["value"]==PART
         and c["footprint"]==PART and c.get("mpn") in (None,PART)
         and c.get("lcsc_sku") in (None,SKU),"CPL identity conflicts with BOM")
    ident=row["identity"]
    need(ident["sku"]==SKU and ident["value"]==ident["cpl_value"]==ident["cpl_footprint"]==PART
         and ident["mpn"] in (None,PART) and ident["fitted"] is not False,
         "Normalized identity conflicts")
    br=_raw_table(raw["bom"],["Reference","Value","Qty","#","LCSC"])
    cr=_raw_table(raw["cpl"],["Ref","Val","Package","PosX","PosY","Rot","Side"])
    bn,cn=b["source_rows"][0],c["source_row"]
    need(2<=bn<=len(br) and 2<=cn<=len(cr)
         and br[bn-1][:3]==[ref,PART,"1"] and br[bn-1][4]==SKU
         and cr[cn-1][:3]==[ref,PART,PART]
         and sum(r[0]==ref for r in br[1:])==sum(r[0]==ref for r in cr[1:])==1,
         "Raw CSV row is ambiguous or changed")
    rowc=cr[cn-1]
    xy=[float(rowc[3]),float(rowc[4])]
    angle=float(rowc[5]);side=rowc[6]
    need(all(map(isfinite,xy+[angle])) and side in ("top","bottom"),"Invalid raw placement")
    pos=row["position"]
    need(pos["status"]=="NOMINAL" and pos["method"]=="CPL+X2_centroid" and not pos["blockers"]
         and not pos["drill_ids"] and pos["cpl_xy_mm"]==xy==[c["x_mm"],c["y_mm"]]
         and pos["nominal_xy_mm"]==xy and pos["cpl_rotation_raw"]==angle==c["rotation_raw"]
         and pos["side"]==side==c["side"] and sorted(pos["pin_labels"])==PINS
         and len(set(pos["site_ids"]))==9,"No unaltered centroid and distinct numbered sites")
    return xy,angle,side,bn,cn

def prove(ref,row,upstream,report,raw,frame,profile,contact):
    """Single exact part, no word prefix or fitted assertion inferred.
    The returned evidence is a PENDING static choice only.
    """
    from ._sop.sop_universal_model_match import checked
    from ._sop.binding import rigid_pose,_transform
    xy,raw_angle,side,bn,cn=identity(ref,row,upstream,report,raw,frame)
    need(profile.index_sha256==INDEX_SHA,"Unexpected official index")
    index=(profile.index_path.parent,profile.index_path.name,INDEX_SHA,128<<20)
    fp=(profile.footprint_root,FP_PATH,FP_SHA,131072)
    step=(profile.model_root,STEP_PATH,STEP_SHA,64<<20)
    checked(*index)
    # Exact declared zero-transformation model and independent raw asset pins.
    pads=pad_shapes(checked(*fp),{"footprint":FP,"path":STEP_PATH})
    asset,soles,dims=mesh_step(checked(*step),Path(STEP_PATH).stem,STEP_SHA)
    need(len(dims)==3 and all(lo<=x<=hi for x,(lo,hi) in zip(dims,RANGES))
         and len(pads)==len(soles)==9 and sorted(num for num,_,_ in pads)==PINS,
         "Exact package dimensions or independent contact count failed")
    need(all(len(a)==4 and all(map(isfinite,a)) and a[0]<a[2] and a[1]<a[3] for a in soles),
         "Invalid full STEP soles")
    site=row["position"]["site_ids"]
    need(side in contact.safe and len(contact.sites[ref])==9 and set(site)==set(contact.sites[ref]),
         "Actual same-side copper sites changed")
    mapping={}
    for key in site:
        face,flash=contact.sites[ref][key]
        pin=flash.pin_number
        need(pin in PINS and pin not in mapping and face==side and flash.polarity=="D"
             and flash.aperture.pad_function.upper() in ("SMDPAD","HEATSINKPAD","COMPONENTPAD"),
             "Incorrect actual copper role or pin")
        p=_copper(flash)
        need(p.is_valid and contact.material.covers(p),"Copper site is outside board material")
        mapping[pin]=(key,p)
    need(sorted(mapping)==PINS and all(all(a[1].disjoint(b[1]) for b in list(mapping.values())[i+1:]) for i,a in enumerate(mapping.values())),
         "Repeated or intersecting copper site")
    matrix=rigid_pose(side,raw_angle%360,xy,contact.thickness)["step_local_to_board"]
    local={num:p for num,_,p in pads}
    contacts={}
    for a in soles:
        sole=box(*a)
        w=Polygon([_transform(matrix,[x,y,0])[:2] for x,y in sole.exterior.coords])
        localhits=[pin for pin,p in local.items() if p.intersection(sole).area>1e-10]
        need(len(localhits)==1,"No single numbered library contact")
        pin=localhits[0];need(pin not in contacts,"Duplicate metal terminal")
        site_id,actual=mapping[pin]
        hits=[n for n,(_,p) in mapping.items() if p.intersection(w).area>1e-10]
        need(hits==[pin] and actual.covers(w) and contact.material.covers(w)
             and local[pin].buffer(1e-9).covers(sole),"Real numbered pad does not contain complete STEP contact")
        contacts[pin]=dict(site=site_id,local_bounds_mm=a,world_bounds_mm=list(w.bounds),
                           clearance_mm=w.distance(actual.boundary))
    need(sorted(contacts)==PINS,"Not all nine distinct physical contacts proved")
    nearest=min(contacts,key=lambda p:box(*contacts[p]["local_bounds_mm"]).distance(Point(*MARKER)))
    need(nearest=="1","Native pin 1 indicator disagrees")
    proof=dict(category=CATEGORY,operator_confirmation_required=True,**DENIED,
               mpn=PART,sku=SKU,manufacturer="Winbond",datasheet=DOCUMENT,
               document_sha256=DOCUMENT_SHA,source_sha256=STEP_SHA,footprint=FP,
               footprint_sha256=FP_SHA,side=side,xy=xy,angle=raw_angle%360,
               asset=asset["name"],step_envelope_mm=dims,contacts=contacts,
               pin1_marker_local_xy=MARKER,bom_row=bn,cpl_row=cn,
               original_reason="no_supported_identity_or_mechanics",
               step_triangles=len(asset["faces"]))
    return proof,asset,(index,fp,step)




# Deliberately separate from non-polar R/C selection; all source bytes are
# rechecked by Review.bind before any candidate is inserted into the preview.
from dataclasses import dataclass
import json
from .viewer3d_assembly import MAX_MODELS,MAX_TRIANGLES,safe_models
from .direct_rc import CATEGORY as RC_CATEGORY

def _encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()

def _seal(evidence):
    return sha256(_encode({k:evidence.get(k) for k in
        ("sources","geometry","named_pending","rc_pending","accepted","exchange_sha256")})).digest()

@dataclass(frozen=True)
class NamedPending:
    assets: bytes
    seal: bytes
    cache: tuple

    def include(self,loaded,evidence,refs):
        from ._sop.generic_import import _plain
        from ._sop.sop_universal_model_match import checked
        need(self.seal==sha256(_seal(evidence)+self.assets).digest(),
             "封装静态证据已改变，请重新核对")
        proofs=evidence["named_pending"]
        need(type(refs) in (tuple,list) and bool(refs) and all(type(r) is str for r in refs)
             and len(refs)==len(set(refs)) and set(refs)<=set(proofs),
             "仅确认待核实的已装配封装位号")
        for record in self.cache:
            _plain(record[0]);checked(*record)
        available=json.loads(self.assets)
        assets,models=dict(loaded.get("smt_assets",{})),list(loaded.get("smt_models",[]))
        selected=set(refs)
        # Retain only an already validated non-polar category after the common
        # scene sanitizer reconstructs each record, not arbitrary attributes.
        prior=set(loaded.get("rc_static_refs",[]))
        for prev in models:
            if "category" in prev:
                need(prev["ref"] in prior and prev["category"]==RC_CATEGORY
                     and prev.get("operator_confirmed_fitted") is True
                     and all(prev.get(k)==v for k,v in DENIED.items()),
                     "先前静态模型类别证据不一致")
        need(prior=={m["ref"] for m in models if m.get("category")==RC_CATEGORY}
             and not (selected & {m["ref"] for m in models}),"静态位号冲突")
        for ref in refs:
            p=proofs[ref];name=p["asset"];asset=available[name]
            need(p["category"]==CATEGORY and p["operator_confirmation_required"] is True
                 and all(p[k]==v for k,v in DENIED.items())
                 and assets.setdefault(name,asset)==asset,"封装静态参考证据冲突")
            models.append(dict(ref=ref,**{k:p[k] for k in ("asset","side","angle","xy","source_sha256")},
                               production_approved=False))
        board=loaded["board"]
        scene=dict(schema="pcba-sop-interactive-review/1",production_approved=False,
                   board=dict(bounds=list(board["bounds"]),thickness=board["thickness"]),
                   models=loaded.get("models",[]),smt_models=models,smt_assets=assets)
        data=safe_models(scene,board["thickness"]);data.pop("source_bounds")
        for model in data["smt_models"]:
            if model["ref"] in selected:
                model.update(category=CATEGORY,operator_confirmed_fitted=True,**DENIED)
            elif model["ref"] in prior:
                model.update(category=RC_CATEGORY,operator_confirmed_fitted=True,**DENIED)
        return {**loaded,**data,"named_static_refs":list(refs),**DENIED}

def prepare_named(rows,report,raw,frame,profile,contact,evidence):
    pending,blocked={},{}
    evidence.update(named_pending=pending,named_blocked=blocked)
    choices=[ref for ref,why in evidence["rejected"].items()
             if why=="no_supported_identity_or_mechanics"
             and (rows.get(ref,{}).get("identity",{}).get("value")==PART or
                  rows.get(ref,{}).get("identity",{}).get("sku")==SKU)]
    if not choices:
        return None
    assets,pins={},set()
    rc_triangles=sum(int(v.get("step_triangles",0)) for v in evidence.get("rc_pending",{}).values())
    triangles=evidence["triangles"]+rc_triangles
    for ref in choices:
        try:
            need(ref not in evidence["accepted"] and ref not in evidence.get("rc_pending",{}),
                 "重复的静态候选")
            proof,asset,records=prove(ref,rows[ref],report["rows"][ref],report,raw,frame,profile,contact)
            need(triangles+proof["step_triangles"]<=MAX_TRIANGLES
                 and len(evidence["accepted"])+len(evidence.get("rc_pending",{}))+len(pending)<MAX_MODELS,
                 "静态参考模型数量超限")
            name=asset["name"]
            need(name not in assets or assets[name]==asset,"同名封装模型不一致")
            pending[ref]=proof; assets[name]=asset;pins.update(records)
            triangles+=proof["step_triangles"]
        except (ValueError,OSError,KeyError,TypeError,IndexError,RuntimeError) as exc:
            blocked[ref]=str(exc) or type(exc).__name__
    if pending:
        data=_encode(assets)
        return NamedPending(data,sha256(_seal(evidence)+data).digest(),tuple(sorted(pins)))
    return None
