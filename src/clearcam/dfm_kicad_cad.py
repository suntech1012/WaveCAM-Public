"""Bounded KiCad native footprint evidence and explicitly confirmed Gerber frame.
No CAD model path resolution, no execution, no real-component or plating verdict."""
from collections import Counter,defaultdict
from math import cos,sin,radians,hypot,isfinite
from pathlib import Path
import re
from .dfm_bom import REF

_MAX_BYTES=12*1024*1024
_MAX_TOKENS=1_000_000
_MAX_DEPTH=96
_TOL=.002
_TOKEN=re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^()\s"]+')
_PAD_ROLES={"COMPONENTPAD","SMDPAD","BGAPAD","CONNECTORPAD","CASTELLATEDPAD"}


def _tree(text):
    stack=[];root=None;end=0
    for i,m in enumerate(_TOKEN.finditer(text),1):
        if i>_MAX_TOKENS or text[end:m.start()].strip():raise ValueError("CAD token limit or invalid syntax")
        tok=m.group();end=m.end()
        if tok=="(":
            node=[]
            if stack:stack[-1].append(node)
            elif root is None:root=node
            else:raise ValueError("multiple CAD root objects")
            stack.append(node)
            if len(stack)>_MAX_DEPTH:raise ValueError("CAD nesting limit")
        elif tok==")":
            if not stack:raise ValueError("unbalanced CAD")
            stack.pop()
        else:
            if not stack or len(tok)>1_000_000:raise ValueError("invalid CAD atom")
            stack[-1].append(re.sub(r'\\(["\\])',r'\1',tok[1:-1]) if tok.startswith('"') else tok)
    if stack or root is None or text[end:].strip():raise ValueError("incomplete CAD")
    return root


def _fields(node,key):
    return [x for x in node if isinstance(x,list) and x and x[0]==key]


def _one(node,key,required=True):
    hits=_fields(node,key)
    if len(hits)>1 or required and not hits:raise ValueError("missing or repeated CAD "+key)
    return hits[0] if hits else None


def _number(x):
    if not isinstance(x,str):raise ValueError("invalid number")
    n=float(x)
    if not isfinite(n) or abs(n)>100000:raise ValueError("out of range")
    return n


def _position(at):
    if len(at) not in {3,4}:raise ValueError("unsupported CAD position")
    return (_number(at[1]),_number(at[2]),_number(at[3]) if len(at)==4 else 0.)


def _footprint(node):
    if len(node)<2 or not isinstance(node[1],str):raise ValueError("bad footprint")
    refs=[x[2] for x in _fields(node,"property") if len(x)>2 and x[1]=="Reference"]
    refs.extend(x[2] for x in _fields(node,"fp_text") if len(x)>2 and x[1]=="reference")
    if not refs or any(not isinstance(x,str) for x in refs) or len(set(refs))!=1 or not REF.fullmatch(refs[0]):
        raise ValueError("missing or ambiguous footprint reference")
    x,y,rot=_position(_one(node,"at"))
    face=_one(node,"layer")
    if len(face)!=2 or face[1] not in {"F.Cu","B.Cu"}:raise ValueError("unknown mounting face")
    attr=_one(node,"attr",False) or ["attr"]
    if not all(isinstance(v,str) for v in attr[1:]):raise ValueError("invalid footprint attributes")
    pads=[]
    for pad in _fields(node,"pad"):
        if len(pad)<4 or not all(isinstance(v,str) for v in pad[1:4]):
            raise ValueError("invalid pad identity")
        pin,kind,shape=pad[1:4]
        xy=_position(_one(pad,"at"))
        ls=_one(pad,"layers")
        if not all(isinstance(v,str) for v in ls[1:]):raise ValueError("invalid pad layers")
        item=dict(pin=pin,kind=kind,shape=shape,local_x=xy[0],local_y=xy[1],layers=ls[1:])
        size=_one(pad,"size",False)
        if size is not None:
            if len(size)!=3:raise ValueError("invalid CAD pad size")
            dims=[_number(size[1]),_number(size[2])]
            if min(dims)<=0:raise ValueError("invalid CAD pad size")
            item["size_mm"]=dims
        ratio=_one(pad,"roundrect_rratio",False)
        if ratio is not None:
            if len(ratio)!=2:raise ValueError("invalid CAD pad corner ratio")
            v=_number(ratio[1])
            if not 0<=v<=.5:raise ValueError("invalid CAD pad corner ratio")
            item["rratio"]=v
        item["rotation_raw"]=xy[2]
        drill=_one(pad,"drill",False)
        item["drill_present"]=drill is not None
        if drill and len(drill)==2 and isinstance(drill[1],str):
            d=_number(drill[1])
            if d>0:item["round_drill_mm"]=d
        # Offset/slotted holes are not guessed as round centers.
        if kind=="np_thru_hole":
            net=_one(pad,"net",False)
            item["no_net"]=net is None or (len(net)>=2 and net[1]=="0")
        pads.append(item)
    def material_fields(names):
        return [x[2].strip() if len(x)>2 and isinstance(x[2],str) else None for x in _fields(node,"property")
                if len(x)>1 and isinstance(x[1],str) and x[1].strip().casefold() in names]
    return dict(ref=refs[0],footprint=node[1],x=x,y=y,rotation_raw=rot,
        lcsc_properties=material_fields({"lcsc","lcsc part #","lcsc part number"}),
        mpn_properties=material_fields({"mpn","manufacturer part number","manufacturer part"}),
        side="top" if face[1]=="F.Cu" else "bottom",attributes=attr[1:],pads=pads)


def read_kicad(path):
    path=Path(path)
    if path.suffix.lower()!=".kicad_pcb" or path.stat().st_size>_MAX_BYTES:
        raise ValueError("选择小于 12 MiB 的 KiCad PCB 文件")
    root=_tree(path.read_text(encoding="utf-8-sig"))
    if not root or root[0]!="kicad_pcb":raise ValueError("not KiCad PCB")
    version=_one(root,"version")
    if len(version)!=2 or not isinstance(version[1],str) or not re.fullmatch(r"20[0-9]{6}",version[1]):
        raise ValueError("unsupported KiCad version")
    setup=_one(root,"setup",False) or []
    origin=_one(setup,"aux_axis_origin",False)
    aux=(_number(origin[1]),_number(origin[2])) if origin and len(origin)==3 else None
    if origin is not None and aux is None:raise ValueError("invalid drill/place origin")
    footprints=[];issues=[];counts=Counter()
    for node in _fields(root,"footprint"):
        # Count raw recognizable refs even on failed footprints, never let a
        # malformed duplicate silently become a unique candidate.
        raw=[x[2] for x in _fields(node,"property") if len(x)>2 and x[1]=="Reference"]
        raw.extend(x[2] for x in _fields(node,"fp_text") if len(x)>2 and x[1]=="reference")
        counts.update(set(x for x in raw if isinstance(x,str) and REF.fullmatch(x)))
        try:footprints.append(_footprint(node))
        except (ValueError,OverflowError) as exc:issues.append(str(exc))
    return dict(version=version[1],aux_origin=aux,footprints=footprints,
                duplicate_refs=sorted(ref for ref,n in counts.items() if n>1),issues=issues)


def _global(c,p,origin):
    # Native KiCad board coordinates Y-down. Positive angle rotates footprint
    # local x/y counter-clockwise in the top-view physical frame.
    a=radians(c["rotation_raw"]);x=p["local_x"];y=p["local_y"]
    return c["x"]+cos(a)*x+sin(a)*y-origin[0], -(c["y"]-sin(a)*x+cos(a)*y-origin[1])


def _copper_identity(c,origin,pads):
    # KiCad serializes footprint-local pad coordinates including the component's
    # native flipped state. Apply the same top-view Y conversion on either
    # face; never mirror or fit coordinates to the observed artwork.
    side_layer="F.Cu" if c["side"]=="top" else "B.Cu"
    wanted=[p for p in c["pads"] if p["kind"] in {"smd","thru_hole","connect"}
        and p["pin"] and (side_layer in p["layers"] or "*.Cu" in p["layers"])]
    if not wanted:return False,0,[]
    actual=pads.get((c["side"],c["ref"]),[])
    used=set();mapping=[]
    for p in wanted:
        x,y=_global(c,p,origin)
        hits=[i for i,(pin,xx,yy) in enumerate(actual) if pin==p["pin"] and hypot(x-xx,y-yy)<=_TOL]
        if len(hits)!=1 or hits[0] in used:return False,len(used),[]
        i=hits[0];used.add(i)
        pin,xx,yy=actual[i]
        mapping.append(dict(ref=c["ref"],pin=pin,side=c["side"],xy=[xx,yy],
                            cad_xy=[x,y],kind=p["kind"],delta_mm=hypot(x-xx,y-yy),
                            cad_shape=p["shape"],cad_size_mm=p.get("size_mm"),
                            cad_rratio=p.get("rratio"),cad_rotation_raw=p.get("rotation_raw")))
    complete=len(used)==len(actual)
    return complete,len(used),mapping if complete else []


def _copper_matches(c,origin,pads):
    complete,n,_=_copper_identity(c,origin,pads)
    return complete,n


def _nominal_mount(c):
    """CAD-defined mounting type, not a declaration of actual fitted material."""
    attrs=set(c["attributes"])
    kinds={p["kind"] for p in c["pads"] if p["kind"]!="np_thru_hole"}
    if "smd" in attrs and "through_hole" not in attrs and kinds=={"smd"}:
        return "SMT"
    if "through_hole" in attrs and "smd" not in attrs and kinds=={"thru_hole"}:
        return "DIP"
    # Hybrid, edge contact, unknown pad type and missing attributes are not
    # silently coerced into a manufacturing process.
    return None

def _hole_matches(c,origin,drills):
    if c["side"]!="top" or not c["pads"] or any(p["kind"]!="np_thru_hole" or not p.get("no_net")
            or "round_drill_mm" not in p for p in c["pads"]):
        return False,0,0,False
    used=set()
    for p in c["pads"]:
        x,y=_global(c,p,origin)
        hits=[i for i,(xx,yy,d,value) in enumerate(drills) if hypot(x-xx,y-yy)<=_TOL and abs(d-p["round_drill_mm"])<=_TOL]
        if len(hits)!=1 or hits[0] in used:return False,len(used),0,False
        used.add(hits[0])
    conflict=any(drills[i][3] is True for i in used)
    return not conflict,len(used),sum(drills[i][3] is False for i in used),conflict


def design_smd_inventory(cad,origin,enabled):
    """All CAD design SMD pads, not fitted inventory. Plain paste-only
    construction apertures are not copper land pads.
    """
    records=[];issues=[];paste_only=0
    if not enabled:return dict(enabled=False,complete=False,records=[],paste_only=0,issues=[])
    for c in cad["footprints"]:
        for p in c["pads"]:
            if p["kind"]!="smd":
                if p["kind"] not in {"thru_hole","np_thru_hole","connect"}:
                    issues.append("unsupported native pad kind")
                continue
            layers=set(p["layers"])
            if layers and layers<={"F.Paste","B.Paste"} and not p.get("drill_present"):
                paste_only+=1;continue
            side="top" if "F.Cu" in layers and "B.Cu" not in layers and "*.Cu" not in layers else "bottom" if "B.Cu" in layers and "F.Cu" not in layers and "*.Cu" not in layers else None
            x,y=_global(c,p,origin)
            records.append(dict(ref=c["ref"],pin=p["pin"],side=side,xy=[x,y],
                                drill_present=p.get("drill_present") is True))
    complete=not (cad["issues"] or cad["duplicate_refs"] or issues)
    return dict(enabled=True,complete=complete,records=records,paste_only=paste_only,
                issues=issues+cad["issues"]+["duplicate reference"]*len(cad["duplicate_refs"]))


def audit_cad(board,source,cad_path,*,origin_mode,confirmed=False):
    import hashlib
    cad_file=Path(cad_path)
    cad_sha=hashlib.sha256(cad_file.read_bytes()).hexdigest() if cad_file.stat().st_size<=_MAX_BYTES else None
    cad=read_kicad(cad_path)
    if origin_mode not in {"board","aux"}:raise ValueError("明确选择 KiCad 原点")
    if origin_mode=="aux" and cad["aux_origin"] is None:
        raise ValueError("CAD 未声明辅助原点；不能猜测平移")
    origin=cad["aux_origin"] if origin_mode=="aux" else (0.,0.)
    byref={c["ref"]:c for c in cad["footprints"] if c["ref"] not in cad["duplicate_refs"]}
    pads=defaultdict(list);drills=[]
    for side,kind in (("top","顶层线路"),("bottom","底层线路")):
        ls=[l for l in board.layers if l.kind==kind]
        if len(ls)!=1:continue
        for f in ls[0].flashes:
            if f.component_ref and f.pin_number and f.polarity=="D" and f.aperture.pad_function in _PAD_ROLES:
                pads[(side,f.component_ref)].append((f.pin_number,f.center.x,f.center.y))
    from .dfm_drill_report import plating
    for layer in board.layers:
        if layer.kind=="钻孔":
            for f in layer.flashes:
                if f.aperture.shape=="C" and f.polarity=="D":
                    drills.append((f.center.x,f.center.y,f.aperture.size_x,plating(layer,f)))
    # Source confirmation is mandatory and never inferred by approximate matches.
    enabled=bool(confirmed and source.get("confirmed_scope") and not board.preview_only_reason)
    results=[];counts=Counter();explanations=Counter();design_pin_maps=[]
    for rec in source["records"]:
        ref=rec["ref"];c=byref.get(ref);row=dict(ref=ref,source_state=rec["state"])
        if not enabled:state="unconfirmed_scope"
        elif c is None:state="unmatched_cad_identity"
        elif rec.get("side")!=c["side"] or "x_mm" not in rec:state="unverified_source_placement"
        elif rec["state"] in {"duplicate_placement_ref","ambiguous_bom","explicit_dnp_in_placement"}:
            state="source_conflict"
        else:
            cx,cy=c["x"]-origin[0],-(c["y"]-origin[1])
            offset=hypot(cx-rec["x_mm"],cy-rec["y_mm"])
            row.update(cad_x_mm=cx,cad_y_mm=cy,cad_offset_mm=offset,cad_side=c["side"],
                       cad_footprint=c["footprint"],cad_attributes=c["attributes"],cad_rotation_raw=c["rotation_raw"])
            if offset>_TOL:state="cad_anchor_mismatch"
            else:
                copper,n,pin_map=_copper_identity(c,origin,pads)
                hole,h,npth,conflict=_hole_matches(c,origin,drills)
                row.update(copper_pad_centers_matched=n,nominal_drill_matches=h,source_npth_matches=npth)
                if conflict:row["cad_drill_plating_conflict"]=True
                if copper and not conflict:
                    design_pin_maps.append(dict(ref=ref,side=c["side"],origin="CPL+CAD+Gerber",
                        mount=_nominal_mount(c),attributes=c["attributes"],pins=pin_map,
                        anchor_xy=[c["x"]-origin[0], -(c["y"]-origin[1])],
                        dnp="dnp" in c["attributes"]))
                if rec["state"]=="placement_only" and "dnp" in c["attributes"] and "exclude_from_bom" in c["attributes"] and copper:
                    state="cad_dnp_excluded_bom"
                elif conflict:state="cad_drill_plating_conflict"
                elif rec["state"]=="no_same_side_attributed_pad" and hole:
                    state="cad_mechanical_hole_datum"
                elif rec["state"]=="outside_nominal_pad_envelope" and copper:
                    state="cad_datum_matches_copper"
                elif rec["state"]=="pad_envelope_agrees":
                    state="cad_anchor_agrees"
                else:state="cad_anchor_only"
        if state in {"cad_dnp_excluded_bom","cad_mechanical_hole_datum","cad_datum_matches_copper"}:
            explanations[state]+=1
        counts[state]+=1;results.append(dict(row,state=state))
    bom_only=[]
    for ref in source["bom_only"]:
        c=byref.get(ref)
        reason="unknown"
        if enabled and c is not None:
            if "exclude_from_pos_files" in c["attributes"]:reason="cad_excluded_from_pos"
            elif "through_hole" in c["attributes"]:reason="cad_through_hole_pos_scope_unknown"
            elif "dnp" in c["attributes"]:reason="cad_dnp_pos_scope_unknown"
        bom_only.append(dict(ref=ref,reason=reason))
        if enabled and c is not None and ref not in source.get("bom_duplicate_refs",[]) and not any(r["ref"]==ref for r in results):
            copper,n,pin_map=_copper_identity(c,origin,pads)
            if copper:
                design_pin_maps.append(dict(ref=ref,side=c["side"],origin="BOM+CAD+Gerber (no CPL)",
                    mount=_nominal_mount(c),attributes=c["attributes"],pins=pin_map,
                        anchor_xy=[c["x"]-origin[0], -(c["y"]-origin[1])],
                    dnp="dnp" in c["attributes"] or ref in source.get("bom_dnp_refs",[])))
    from .dfm_native_npth import inventory as native_npth_inventory
    smd_inventory=design_smd_inventory(cad,origin,enabled)
    if cad_sha and hashlib.sha256(cad_file.read_bytes()).hexdigest()==cad_sha:
        smd_inventory["npth_inventory"]=native_npth_inventory(board,cad,origin,enabled,cad_path=cad_file,cad_sha=cad_sha)
        if smd_inventory["npth_inventory"] is not None:
            smd_inventory["all_pad_source"]=dict(board_key=smd_inventory["npth_inventory"]["board_key"],
                    cad_file=str(cad_file),cad_sha=cad_sha,origin=list(origin))
            if confirmed is True and source.get("confirmed_scope") is True:
                # Keep this ephemeral. A new Job requires a fresh same-version audit.
                smd_inventory["via_job_sha"]=(board.reported_job or {}).get("source_sha256")
    if "t21_source" in source:
        from .dfm_t21_scope import design
        smd_inventory["t21_scope"]=(design(source,cad,results,smd_inventory,design_pin_maps)
                                    if enabled and confirmed is True else None)
    return dict(source=Path(cad_path).name,version=cad["version"],origin=list(origin),origin_mode=origin_mode,
        enabled=enabled,cad_footprints=len(cad["footprints"]),parse_issues=cad["issues"],duplicate_refs=cad["duplicate_refs"],
        counts=dict(counts),explained=dict(explanations),records=results,bom_only=bom_only,
        design_pin_maps=design_pin_maps,
        design_smd_inventory=smd_inventory,
        scope="design_intent_and_coordinate_only",standalone_cad=source.get("standalone_cad") is True)


def evidence_rows(report):
    if not report:return []
    c=report["counts"];e=report["explained"]
    def row(status,desc):
        return (status,"KiCad 原生 CAD 装配差异核对",None,None,"",None,None,"",desc,"本地 CAD 设计资料","","装配资料")
    if report.get("standalone_cad"):
        inv=report["design_smd_inventory"]
        return [row("资料补充" if report["enabled"] else "待补证据",
                    f"独立原生CAD：{report['cad_footprints']} 个设计足迹，{len(inv['records'])} 个设计SMD焊盘；"
                    "同版/原点确认后对明确源Gerber焊盘及钻孔进行规则核验。未导入BOM或坐标，不推断实装范围。")]
    out=[row("资料补充",f"CAD {report['cad_footprints']} 个足迹，明确 DNP 且 BOM 排除、同面铜坐标一致 "
        f"{e.get('cad_dnp_excluded_bom',0)} 项；机械 NPTH 设计及名义钻孔定位 {e.get('cad_mechanical_hole_datum',0)} 项；"
        f"明确 CAD 基准与铜中心一致的偏置 {e.get('cad_datum_matches_copper',0)} 项；"
        f"其中源钻孔文件声明 NPTH 且匹配 {sum(r.get('source_npth_matches',0) for r in report['records'])} 个名义孔。 "
        "不代表成品镀孔、实际装配或质量合格。")]
    mapped=report.get("design_pin_maps",[])
    if mapped:
        side=Counter(x["side"] for x in mapped)
        bom_only=sum(x["origin"].startswith("BOM+") for x in mapped)
        pins=sum(len(x["pins"]) for x in mapped)
        out.append(row("资料补充",f"CAD 与 Gerber 明确的同面位号/引脚/中心逐一关联：{len(mapped)} 个元件、{pins} 个焊盘位置；"
            f"顶面 {side['top']}、底面 {side['bottom']}、仅 BOM 无坐标表 {bom_only}。"
            "设计安装类型与实际物料/装配范围分开；不按封装名称猜测，不认定所有器件已贴装。"))
    unresolved=sum(c.values())-c.get("cad_anchor_agrees",0)-sum(e.values())
    if unresolved or report["duplicate_refs"] or report["parse_issues"] or report["bom_only"]:
        out.append(row("待补证据",f"其余 CAD 对应候选 {unresolved}；BOM 独有位置 {len(report['bom_only'])}，"
            "插件/测试点/工艺范围仍需确认；CAD 设计属性不替代生产确认。"))
    return out
