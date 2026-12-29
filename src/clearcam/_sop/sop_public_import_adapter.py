"""Read-only public WaveCAM fallback; not the private current DFM interface.
Recreated after cloud reset, never infers a pose/pin map or production approval.
"""
from collections import Counter,defaultdict
from pathlib import Path
from math import isfinite
import csv,io,re,zipfile
BASELINE="WaveCAM-Public 1.5.0 / 2393c285d5602b0ebfbb36fc28e89811096b911c"
MAX_ROWS=30000
MAX_COLS=128
def enabled():
    return (Path(__file__).resolve().parent.parent/"WaveCAM-GitHub/PUBLIC_BASELINE_NOT_PRIVATE_LATEST.txt").is_file()
def require(ok,msg):
    if not ok:raise ValueError(msg)
def geometry_summary(board):
    from clearcam.simulate import outline_layer,closed_loop_points
    l=outline_layer(board);loops=[] if l is None else closed_loop_points(l)
    polygons=[[(float(p.x),float(p.y)) for p in loop] for loop in loops];pts=[p for loop in polygons for p in loop];dim=None
    if pts and all(isfinite(x) and isfinite(y) for x,y in pts):
        xs,ys=zip(*pts)
        if min(xs)<max(xs) and min(ys)<max(ys):dim=[max(xs)-min(xs),max(ys)-min(ys)]
    return dict(layers=len(board.layers),profile_role="公开版本轮廓预览（未核准）" if dim else "无可定位板框",verified_outline=False,
                dimensions_mm=dim,native_outline=polygons,preview_only=True,source_revision="",evidence_scope=BASELINE,
                native_preview_reason=str(getattr(board,"preview_only_reason","") or ""),
                source_layers=[dict(name=l.name,kind=l.kind,negative=l.negative,flashes=len(l.flashes)) for l in board.layers])
def _table(path,check):
    path=Path(path)
    if path.suffix.lower()==".xlsx":
        from openpyxl import load_workbook
        with zipfile.ZipFile(path) as z:
            infos=z.infolist();require(len(infos)<=1024 and sum(i.file_size for i in infos)<=32*1024*1024,"Excel archive bound")
            for x in infos:
                if x.filename.endswith((".xml",".rels")):require(not re.search(rb"<!\s*(DOCTYPE|ENTITY)",z.read(x).replace(b"\0",b""),re.I),"Unsafe XML")
        book=load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            require(len(book.worksheets)<=20,"Too many sheets")
            found=[]
            for s in book.worksheets:
                if s.sheet_state!="visible":continue
                m=check(list(enumerate(s.iter_rows(max_row=30,max_col=MAX_COLS,values_only=True),1)))
                if m:found.append((s,m))
            require(len(found)==1,"Ambiguous Excel header")
            s,m=found[0];require((s.max_row or 0)<=MAX_ROWS and (s.max_column or 0)<=MAX_COLS,"Table bound")
            if s.max_row is None or s.max_column is None:s.reset_dimensions()
            rows=list(enumerate(s.iter_rows(max_row=min(s.max_row or MAX_ROWS+1,MAX_ROWS+1),max_col=MAX_COLS,values_only=True),1))
            require(len(rows)<=MAX_ROWS or not any(v is not None for v in rows[-1][1]),"Too many rows")
            return rows[:MAX_ROWS],m,s.title
        finally:book.close()
    raw=path.read_bytes();encs=("utf-16","utf-8-sig","gb18030") if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else ("utf-8-sig","gb18030")
    for enc in encs:
        try:s=raw.decode(enc);break
        except UnicodeDecodeError:continue
    else:raise ValueError("Bad encoding")
    require("\0" not in s,"NUL")
    found=[]
    for sep in (",","\t",";"):
        rows=list(enumerate(csv.reader(io.StringIO(s),delimiter=sep),1))
        if len(rows)>MAX_ROWS or any(len(x)>MAX_COLS for _,x in rows):continue
        m=check(rows)
        if m:found.append((rows,m,None))
    require(len(found)==1,"Ambiguous CSV header")
    return found[0]
def _bom(path):
    from .generic_import import _sop_native_parsers
    b = _sop_native_parsers()
    r=b.read_bom(path);lines,(header,cols),sheet=_table(path,b._peek);hdr=next(row for n,row in lines if n==header)
    aliases=dict(b.ALIASES)
    aliases.update({k:{b._header(x) for x in v} for k,v in {
      "material":("Material Code","Material Number","物料号","零件编码","原材料编码"),"mpn":("MPN","Manufacturer Part Number","制造商料号"),
      "sku":("LCSC Part #","JLCPCB Part #","Supplier SKU","LCSC"),"description":("Description","Material Description","物料描述","器件描述","原材料描述"),
      "value":("Value","Component Value","元件值"),"comment":("Comment",),"footprint":("Footprint","PCB Footprint","封装"),
      "revision":("PCB Revision","Board Revision","Revision","版本"),"process":("Process","Operation","工序"),"quota":("物料定额",),"measure_unit":("计量单位",),"alternate_group":("替代项目组",),
      "brand":("Brand","品牌"),"drawing":("Drawing Number","图号"),"remarks":("Remarks","备注"),"supplier_sku":("JLCPCB Part #",)
    }.items()})
    keys=("revision","material","mpn","sku","description","value","footprint","qty","process","quota","measure_unit","alternate_group","comment","supplier_sku","brand","drawing","remarks")
    c={k:[(i,str(v)) for i,v in enumerate(hdr) if b._header(v) in aliases[k]] for k in keys}
    rows={};occ=Counter();ri=cols["refs"][0]
    for n,row in lines:
        if n<=header:continue
        refs,_=b._extract_refs(row[ri] if ri<len(row) else None);occ.update(refs)
        fields={k:[dict(column=label,column_number=i+1,raw=None if i>=len(row) or row[i] is None or not str(row[i]).strip() else str(row[i])) for i,label in cs] for k,cs in c.items()}
        if refs or any(f["raw"] is not None for f in fields["material"]):rows[n]=dict(source_row=n,sheet=sheet,header_row=header,fields=fields)
    out={}
    for ref,(state,ns) in r.index.items():
        src=[rows[n] for n in ns]
        def val(k):
            vals={v["raw"] for v in src[0]["fields"][k] if v["raw"] is not None} if len(src)==1 and occ[ref]==1 else set()
            return next(iter(vals)) if len(vals)==1 else None
        out[ref]=dict(state=state,revision=val("revision"),source_rows=list(ns),source_records=src,**{k:val(k) for k in ("comment","material","mpn","sku","description","value","footprint","process","quota","measure_unit","alternate_group","brand","drawing","remarks")})
        if not out[ref]["value"]:out[ref]["value"]=val("comment")
    placed={n for v in out.values() for n in v["source_rows"]}
    return out,sorted(k for k,v in occ.items() if v>1 and k in out),[v for k,v in rows.items() if k not in placed],list(r.issues),list(r.notes)
def _cpl(path,unit):
    from .generic_import import _sop_native_parsers
    b = _sop_native_parsers()
    _header,REF = b._header,b.REF
    alias={k:{_header(x) for x in v} for k,v in {
      "ref":("Designator","Ref","RefDes","Reference"),"x":("Mid X","Center X","PosX","X","Mid X mm","X mm","Mid X mil","X mil","Mid X inch","X inch"),
      "y":("Mid Y","Center Y","PosY","Y","Mid Y mm","Y mm","Mid Y mil","Y mil","Mid Y inch","Y inch"),
      "revision":("PCB Revision","Board Revision","Revision","版本"),"side":("Layer","Side"),"angle":("Rotation","Rot","Angle","Board CCW Deg"),"footprint":("Footprint","PCB Footprint","Package"),"value":("Val","Value"),"lcsc_sku":("LCSC","LCSC Part #"),"mpn":("MPN","Manufacturer Part Number")
    }.items()}
    alias.update(dnp=b.ALIASES["dnp"],status=b.ALIASES["status"])
    def check(lines):
        for n,row in lines[:30]:
            found={k:[i for i,v in enumerate(row) if _header(v) in vs] for k,vs in alias.items()}
            if all(len(found[k])==1 for k in ("ref","x","y","side","angle")) and all(len(cols)<=1 for cols in found.values()):return n,{k:v[0] for k,v in found.items() if v}
    lines,(h,c),sheet=_table(path,check);hdr=next(row for n,row in lines if n==h)
    for k in ("x","y"):
        for suffix in ("mm","mil","inch"):
            if _header(hdr[c[k]]).endswith(suffix):require(unit==suffix,"Explicit CPL header unit disagrees with chosen unit")
    factor={"mm":1.,"mil":.0254,"inch":25.4}[unit];out=[]
    for n,row in lines:
        if n<=h or not any(v is not None and str(v).strip() for v in row):continue
        def v(k):return row[c[k]] if k in c and c[k]<len(row) else None
        ref=str(v("ref") or "").strip().upper();require(REF.fullmatch(ref) is not None,"Invalid reference")
        try:x,y,a=(float(v(k)) for k in ("x","y","angle"))
        except (ValueError,TypeError):raise ValueError("Invalid CPL numeric")
        require(all(isfinite(t) and abs(t)<1e9 for t in (x,y,a)),"Invalid CPL numeric")
        side={"top":"top","bottom":"bottom","front":"top","back":"bottom","f.cu":"top","b.cu":"bottom"}.get(str(v("side") or "").strip().casefold());require(side is not None,"Unknown side")
        flag,fit=_header(v("dnp")),_header(v("status"))
        require((not flag or flag in b.YES|b.NO|b.DNP) and (not fit or fit in b.YES|b.NO|b.DNP|b.FITTED),"未知 CPL 装配状态")
        off=flag in b.YES|b.DNP or fit in b.NO|b.DNP
        require(not (off and (flag in b.NO or fit in b.YES|b.FITTED)),"CPL 装配状态冲突")
        out.append(dict(ref=ref,dnp=off,revision=v("revision"),source_row=n,x_mm=x*factor,y_mm=y*factor,rotation_raw=a,side=side,footprint=str(v("footprint")) if v("footprint") is not None else None,**{k:str(v(k)).strip() if v(k) is not None else None for k in ("value","lcsc_sku","mpn")},state="raw_cpl",issue=""))
    require(bool(out),"No CPL records");return out
def _gerber_header(path):
    p=Path(path);heads=[]
    if p.suffix.lower()==".zip":
        with zipfile.ZipFile(p) as z:
            for f in z.infolist():
                if not f.is_dir():
                    with z.open(f) as s:heads.append((f.filename,s.read(65536)))
    else:
        for f in p.rglob("*") if p.is_dir() else [p]:
            if f.is_file():
                with f.open("rb") as s:heads.append((f.name,s.read(65536)))
    rows=[]
    for n,b in heads:
        txt=b.decode("ascii","replace");ff=re.findall(r"(?:%|#@! )TF\.FileFunction,([^*]+)\*",txt);pr=re.findall(r"(?:%|#@! )TF\.ProjectId,([^*]+)\*",txt)
        if ff or pr:rows.append(dict(name=Path(n).name,file_function=ff,project_id=pr))
    levels=sorted(int(m[1]) for row in rows for x in row["file_function"] if (m:=re.match(r"(?i)copper,l(\d+),",x)))
    variants={p for row in rows for p in row["project_id"]}
    return rows,levels,next(iter(variants)).split(",") if len(variants)==1 else None
def inventory(paths,source_files,opts):
    from ..direct_sources import read_cam
    board=read_cam(paths["gerber"]);g=geometry_summary(board);b,dups,non,bissues,bnotes=_bom(paths["bom"]);c=_cpl(paths["cpl"],opts["unit"])
    group=defaultdict(list)
    for pos in c:group[pos["ref"]].append(pos)
    rows={};dnp=[]
    for ref in sorted(set(b)|set(group)):
        bom=b.get(ref);positions=group.get(ref,[]);off=bool(bom and bom["state"]=="dnp")
        if off:dnp.append(ref)
        conflict=ref in dups or len(positions)>1;status="conflict" if conflict else "dnp" if off else "missing_source" if bom is None or not positions else "unverified"
        issues=["需独立核验 X2 和坐标"]
        if conflict:issues.append("重复位号")
        if off:issues.append("明确不装")
        if bom is None:issues.append("缺 BOM")
        if not positions:issues.append("缺 CPL")
        rows[ref]=dict(ref=ref,status=status,bom=bom,cpl_records=positions,candidate_pose=None,pose=None,pin_map=None,dnp=off,fitted=None,production_approved=False,exact_3d_allowed=False,issues=issues)
    attrs,levels,project=_gerber_header(paths["gerber"]);g["raw_file_attributes"]=attrs;g["copper_levels_declared"]=levels
    rev=project[-1] if project and len(project)==3 else None;g["source_revision"]=rev or ""
    blockers=["三源清点不代表自动定位及生产批准"]
    if g["native_preview_reason"]:blockers.append(g["native_preview_reason"])
    if levels and levels!=list(range(1,max(levels)+1)):blockers.append("Gerber铜层文件层级标识不连续，完整物理层叠待核")
    if rev and opts["declared_revision"] and rev!=opts["declared_revision"]:blockers.append("版本声明不同")
    if opts.get("gerber_scope")=="panel" and opts.get("cpl_scope")=="single":blockers.append("拼板Gerber/单板CPL未获准变换")
    audit=dict(records=c,confirmed_scope=False,unit=opts["unit"],bom_duplicate_refs=dups,bom_dnp_refs=dnp,bom_issues=bissues,bom_notes=bnotes,bom_file=source_files["bom"]["file"],placement_file=source_files["cpl"]["file"],gerber_only=[],gerber_ref_coverage="not_available",backend=BASELINE)
    return board,dict(schema="pcba-sop/product-evidence/1",bom_metadata_version=2,table_adapters={},sources=source_files,job_project=project[0] if project else None,job_revision=rev,declared_revision=opts["declared_revision"],same_revision_asserted=opts["same_revision"],gerber_scope=opts.get("gerber_scope"),cpl_scope=opts.get("cpl_scope"),frame_asserted=opts["frame"],unit=opts["unit"],scope_confirmed_by_operator=False,geometry=g,source_audit=audit,bom_nonplacement_records=non,counts=dict(bom=len(b),cpl_records=len(c),union=len(rows),same_side_envelope=0,statuses=dict(Counter(r["status"] for r in rows.values()))),rows=rows,blockers=blockers,production_approved=False)
