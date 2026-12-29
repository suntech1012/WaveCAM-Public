"""Explicitly confirmed BOM/CPL and Gerber pad identity/coordinate audit.
No conversion guesses, fittedness, physical body sizes, or production pass."""
from collections import Counter,defaultdict
import csv,io,re,math,shlex
from pathlib import Path
from .dfm_bom import read_bom,_header,_extract_refs,REF

_LIMIT=8*1024*1024
_MAX_ROWS=30000
_UNITS={"mm":1.,"mil":.0254,"inch":25.4}
_PAD_ROLES={"COMPONENTPAD","SMDPAD","BGAPAD","CONNECTORPAD","CASTELLATEDPAD"}
_NUM=re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))(mm|mil|in|inch)?",re.I)


def _csv(path):
    path=Path(path)
    if path.suffix.lower() not in {".csv",".tsv"} or path.stat().st_size>_LIMIT:
        raise ValueError("选择小于 8 MiB 的 CSV/TSV")
    raw=path.read_bytes()
    for enc in ("utf-8-sig","gb18030","cp1252"):
        try:text=raw.decode(enc);break
        except UnicodeDecodeError:continue
    else:raise ValueError("无法解码文件")
    if "\0" in text:raise ValueError("文件含无效字符")
    delimiter="\t" if path.suffix.lower()==".tsv" else ","
    rows=[]
    for line in csv.reader(io.StringIO(text),delimiter=delimiter):
        if len(line)>128 or len(rows)>=_MAX_ROWS:raise ValueError("表格超限")
        rows.append(line)
    if not rows:raise ValueError("空表格")
    return rows


def _cols(header, aliases):
    result={}
    for key,names in aliases.items():
        hits=[i for i,v in enumerate(header) if _header(v) in names]
        if len(hits)>1:raise ValueError("重复字段："+key)
        if hits:result[key]=hits[0]
    return result


def _scalar(s,unit=None):
    m=_NUM.fullmatch(str(s).strip())
    if not m:raise ValueError("invalid numeric value")
    value=float(m[1])
    suffix=m[2].lower() if m[2] else None
    if suffix=="in":suffix="inch"
    if suffix and suffix!=unit:raise ValueError("explicit unit conflicts with selected unit")
    if not math.isfinite(value) or abs(value)>1e7:raise ValueError("numeric out of range")
    return value * (_UNITS[unit] if unit else 1.)


def _native_candidates(path):
    # Some manufacturing exports use tab-separated fields in a .csv file.
    # Accept a delimiter only through the caller's exact named-header proof;
    # contradictory interpretations must be rejected, never guessed.
    p=Path(path)
    suffix=p.suffix.lower()
    if suffix not in {".csv",".tsv",".txt"} or not 0<p.stat().st_size<=_LIMIT:
        raise ValueError("请选择小于 8 MiB 的 CSV/TSV/原生坐标文本")
    raw=p.read_bytes();text=None
    for enc in (("utf-16","utf-8-sig","gb18030") if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else ("utf-8-sig","gb18030","cp1252")):
        try:text=raw.decode(enc);break
        except UnicodeDecodeError:continue
    if text is None or "\0" in text:raise ValueError("无法解析坐标文本")
    order=("\t",",",";") if suffix in {".tsv",".txt"} else (",","\t",";")
    for delim in order:
        try:
            rows=[]
            for row in csv.reader(io.StringIO(text),delimiter=delim):
                if len(row)>128 or len(rows)>=_MAX_ROWS:break
                rows.append(row)
            else:
                if rows:yield rows
        except csv.Error:continue
    # Only the explicitly supported native text format may use quoted
    # whitespace tables. Never reinterpret malformed CSV as whitespace.
    if suffix==".txt" and len(text.splitlines())<=_MAX_ROWS:
        try:
            rows=[shlex.split(line,posix=True) for line in text.splitlines() if line.strip()]
            if all(len(x)<=128 for x in rows):yield rows
        except ValueError:pass

def read_native_placement(path,unit):
    """Explicit unit; native rotations kept raw until caller confirms convention."""
    if unit not in _UNITS:raise ValueError("必须明确选择坐标单位")
    aliases={k:set(map(_header,v)) for k,v in {
        "ref":("Ref","RefDes","Designator","Reference"),
        "x":("PosX","Mid X","Center X","Center X mm","X mm","Mid X mm","Center X mil","X mil","Mid X mil","Center X inch","X inch"),
        "y":("PosY","Mid Y","Center Y","Center Y mm","Y mm","Mid Y mm","Center Y mil","Y mil","Mid Y mil","Center Y inch","Y inch"),
        "angle":("Rot","Rotation","Board CCW Deg","Rotation Deg"),
        "side":("Side","Layer"),
        "footprint":("Package","Footprint"),
    }.items()}
    found=[]
    for rows in _native_candidates(path):
        for i,header in enumerate(rows[:30]):
            candidate=_cols(header,aliases)
            if {"ref","x","y","angle","side"}<=set(candidate):
                for k in ("x","y"):
                    h=_header(header[candidate[k]])
                    declared=next((u for u in ("mm","mil","inch") if h.endswith(u)),None)
                    if declared and declared!=unit:raise ValueError("坐标列单位与所选单位冲突")
                found.append((rows,candidate,i+1));break
    if not found:raise ValueError("无法识别明确的位号、中心X/Y、旋转角度和装配面字段")
    # Multiple equivalent tokenizations are harmless; contradictory ones
    # must not be selected silently.
    first=found[0]
    def key(t):
        rows,cols,start=t
        return [tuple(row[cols[k]] if k in cols and cols[k]<len(row) else "" for k in ("ref","x","y","angle","side","footprint")) for row in rows[start:] if any(v.strip() for v in row)]
    if any(key(x)!=key(first) for x in found[1:]):raise ValueError("原生坐标分隔方式存在歧义")
    rows,cols,start=first
    result=[]
    for number,row in enumerate(rows[start:],start+1):
        if not any(x.strip() for x in row):continue
        get=lambda k:row[cols[k]].strip() if k in cols and cols[k]<len(row) else ""
        ref=get("ref");item=dict(ref=ref,source_row=number)
        try:
            if not REF.fullmatch(ref):raise ValueError("invalid or noncanonical ref")
            x,y=_scalar(get("x"),unit),_scalar(get("y"),unit)
            raw_angle=re.sub(r"(?:deg|°)$","",get("angle"),flags=re.I).strip()
            angle=_scalar(raw_angle)
            side={"top":"top","toplayer":"top","bottom":"bottom","bottomlayer":"bottom"}.get(_header(get("side")))
            if not side:raise ValueError("explicit side required")
            if max(abs(x),abs(y))>100000:raise ValueError("coordinate out of bounds")
            item.update(x_mm=x,y_mm=y,rotation_raw=angle,side=side,footprint=get("footprint")[:256])
        except ValueError as exc:item["issue"]=str(exc)
        result.append(item)
    if not result:raise ValueError("坐标表没有明细")
    return result


def supplier_skus(path,bom):
    """LCSC identifiers remain supplier SKUs, never internal code or MPN."""
    rows=_csv(path);cols=None
    aliases={"ref":set(map(_header,("Reference","Designator","Ref","RefDes","Designators","位号"))),
             "sku":set(map(_header,("LCSC","LCSC Part #","LCSC Part Number")))}
    for i,header in enumerate(rows[:30]):
        candidate=_cols(header,aliases)
        if {"ref","sku"}<=set(candidate):cols=candidate;start=i+1;break
    if cols is None:return {}
    ids=defaultdict(list)
    for row in rows[start:]:
        if len(row)<=max(cols.values()):continue
        refs,_=_extract_refs(row[cols["ref"]])
        sku=row[cols["sku"]].strip()
        for ref in refs:ids[ref].append(sku)
    return {ref:values[0] for ref,values in ids.items() if ref in bom.index and ref not in bom.duplicate_refs and len(values)==1
            and re.fullmatch(r"C[0-9]{1,12}",values[0])}


def audit_sources(board,bom_path,placement_path,*,unit,confirmed=False,
                  verified_parts_path=None,parts_confirmed=False):
    from .dfm_t21_scope import begin, bind_source
    binding=begin(board,bom_path,placement_path,confirmed,verified_parts_path,parts_confirmed)
    bom=read_bom(bom_path)
    placement=read_native_placement(placement_path,unit)
    skus=supplier_skus(bom_path,bom) if Path(bom_path).suffix.lower() in {".csv",".tsv"} else {
        ref:sku for ref,sku in bom.skus.items() if re.fullmatch(r"C[0-9]{1,12}",sku)}
    refs=Counter(r["ref"] for r in placement)
    layers={"top":[l for l in board.layers if l.kind=="顶层线路"],
            "bottom":[l for l in board.layers if l.kind=="底层线路"]}
    pad_index=defaultdict(list)
    for side,group in layers.items():
        # Ambiguous layer selection is not collapsed into one copper surface.
        if len(group)!=1:continue
        for f in group[0].flashes:
            if (not f.component_ref or not f.pin_number or f.polarity!="D"
                    or f.aperture.pad_function not in _PAD_ROLES):
                continue
            r=f.aperture.max_radius
            if not math.isfinite(r) or r<=0:continue
            pad_index[(side,f.component_ref)].append((f.center.x,f.center.y,r,f.pin_number))
    byref={r["ref"]:r for r in placement if refs[r["ref"]]==1 and not r.get("issue")}
    counts=Counter();records=[];bounds=board.bounds
    for source in placement:
        r=dict(source)
        ref=r["ref"]
        if ref in skus:r["lcsc_sku"]=skus[ref]
        if refs[ref]!=1:r["issue"]="duplicate_placement_ref"
        elif not r.get("issue") and ref not in bom.index:r["issue"]="placement_only"
        elif not r.get("issue") and bom.index[ref][0]=="dnp":r["issue"]="explicit_dnp_in_placement"
        elif not r.get("issue") and ref in bom.duplicate_refs:r["issue"]="ambiguous_bom"
        if r.get("issue"):state=r["issue"]
        elif not confirmed:state="unconfirmed_revision_origin"
        elif board.preview_only_reason:state="board_preview_only"
        elif (bounds is None or not (bounds.left<=r["x_mm"]<=bounds.right and bounds.bottom<=r["y_mm"]<=bounds.top)):
            state="outside_board_bounds"
        elif len(layers[r["side"]])!=1:state="ambiguous_or_missing_same_side_layer"
        else:
            pads=pad_index.get((r["side"],ref),[])
            if not pads:state="no_same_side_attributed_pad"
            else:
                # Conservative nominal union bounding box, NOT an actual
                # part-body envelope or solder-pin overlap. A centroid may be
                # legitimately outside pad bounds (e.g. connector datum).
                left=min(x-rad for x,y,rad,pin in pads);right=max(x+rad for x,y,rad,pin in pads)
                bottom=min(y-rad for x,y,rad,pin in pads);top=max(y+rad for x,y,rad,pin in pads)
                x,y=r["x_mm"],r["y_mm"]
                dist=math.hypot(max(left-x,0,x-right),max(bottom-y,0,y-top))
                r.update(pad_occurrences=len(pads),pad_pins=sorted({p[3] for p in pads}),nominal_pad_envelope_mm=[left,bottom,right,top],
                         nominal_envelope_distance_mm=dist)
                state="pad_envelope_agrees" if dist<=.002 else "outside_nominal_pad_envelope"
        counts[state]+=1;r["state"]=state;records.append(r)
    bom_only=sorted(set(bom.index)-set(refs))
    matched=sorted((set(bom.index)&set(byref))-bom.duplicate_refs)
    gerber_refs={ref for side,ref in pad_index}
    report=dict(bom_file=Path(bom_path).name,placement_file=Path(placement_path).name,
        unit=unit,confirmed_scope=bool(confirmed),bom_refs=len(bom.index),placements=len(placement),
        matched_refs=len(matched),bom_only=bom_only,placement_only=sorted(set(refs)-set(bom.index)),
        bom_issues=[list(x) for x in bom.issues],bom_notes=list(bom.notes),lcsc_sku_count=len(skus),
        bom_duplicate_refs=sorted(bom.duplicate_refs),bom_dnp_refs=sorted(r for r,v in bom.index.items() if v[0]=="dnp"),
        gerber_ref_count=len(gerber_refs),gerber_only=sorted(gerber_refs-set(bom.index)),
        counts=dict(counts),records=records,scope="design_identity_and_nominal_coordinate_only")
    bind_source(report,binding,bom,skus)
    return report


def evidence_rows(report):
    if not report:return []
    c=report["counts"]
    def row(status,detail):
        return (status,"BOM/坐标/Gerber 同版核对",None,None,"",None,None,"",detail,"本地装配资料","","装配资料")
    out=[row("资料补充",f"BOM {report['bom_refs']} 个位号，坐标 {report['placements']} 条，"
        f"唯一位号关联 {report['matched_refs']} 个，LCSC SKU {report['lcsc_sku_count']} 个。"
        f"同面明确铜焊盘名义范围一致 {c.get('pad_envelope_agrees',0)} 个；"
        "保留源坐标旋转，未认定物料尺寸、贴装状态或成品焊接。")]
    if (report["bom_only"] or report["placement_only"] or report["gerber_only"] or report["bom_issues"] or report["bom_notes"]
            or c.get("pad_envelope_agrees",0)!=report["placements"]):
        out.append(row("待补证据",f"BOM独有 {len(report['bom_only'])}、坐标独有 {len(report['placement_only'])}、"
            f"Gerber独有位号 {len(report['gerber_only'])}；其他定位待确认 "
            f"{max(0,report['placements']-c.get('pad_envelope_agrees',0)-report.get('native_cad_explained',0))} 条；"
            f"另有 {report.get('native_cad_explained',0)} 条已由明确 CAD 设计证据解释。"
            "未出现不等于不装，禁止猜测偏移、镜像或组装工艺。"))
    return out
