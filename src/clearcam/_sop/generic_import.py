"""Three-source local product evidence intake; no native CAD or production approval."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from hashlib import sha256
import json
import os
import zipfile
from tempfile import TemporaryDirectory
from ..direct_sources import read_cam, connect_wavecam, geometry_summary

SCHEMA = "pcba-sop/product-evidence/1"
FRAME = "TOP_VIEW_XY_CCW_DEG"
MAX_CAM = 128 * 1024 * 1024
MAX_BOM = 8 * 1024 * 1024
MAX_BUNDLE = 280 * 1024 * 1024

@dataclass
class GenericImport:
    board: object
    report: dict
    _paths: dict = field(repr=False)
    _options: dict = field(repr=False)
    _payload: bytes | None = field(default=None,repr=False)
    def freeze(self, *args, **kwargs):
        raise ValueError("仅产品资料设计核对；生产版本、装配范围和工艺未批准，禁止冻结")

def _require(ok, message):
    if not ok:
        raise ValueError(message)

def _plain(path):
    p = Path(path).expanduser().absolute()
    _require(not str(p).startswith(("\\\\", "//")), "选择本机文件，不支持 UNC 路径")
    _require(not any(x.is_symlink() or (hasattr(x,"is_junction") and x.is_junction()) for x in [p,*p.parents]),"不允许重定向路径")
    _require(p.exists(), f"来源不存在：{p.name}")
    return p

def _snapshot_file(path, folder, limit, suffixes=None):
    p = _plain(path)
    _require(p.is_file() and 0<p.stat().st_size<=limit, f"来源非普通文件、为空或超限：{p.name}")
    _require(suffixes is None or p.suffix.lower() in suffixes, f"不支持来源格式：{p.suffix}")
    data = p.read_bytes()
    _require(0<len(data)<=limit, f"来源过大：{p.name}")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder/p.name
    dest.write_bytes(data)
    return dest, {"file":p.name,"bytes":len(data),"sha256":sha256(data).hexdigest()}

def _cam_snapshot(path, folder):
    connect_wavecam()
    from clearcam.project import is_supported,is_jlc_cam_bare_name
    p = _plain(path)
    folder.mkdir(parents=True,exist_ok=True)
    if p.is_file():
        dest, evidence = _snapshot_file(p, folder, MAX_CAM)
        if dest.suffix.lower()==".zip":
            with zipfile.ZipFile(dest) as z:
                members=z.infolist()
                _require(len(members)<=4096 and sum(m.file_size for m in members)<=256*1024*1024
                         and all(m.file_size<=MAX_CAM for m in members),"Gerber ZIP 解压大小或条目超限")
                # Native loader chooses the directory with most layers. Reject
                # multiple competing directories rather than guessing board revision.
                candidates=Counter()
                for m in members:
                    rel=PurePosixPath(m.filename.replace("\\","/"))
                    if not m.is_dir() and (is_supported(Path(rel.name)) or is_jlc_cam_bare_name(Path(rel.name))):
                        candidates[str(rel.parent)]+=1
                _require(len(candidates)<=1,"ZIP 内多组制造目录，先选择单一产品版本")
        else:
            _require(is_supported(dest) or is_jlc_cam_bare_name(dest),"请选择 Gerber ZIP、板层文件或展开后的目录")
        return dest,evidence
    _require(p.is_dir(),"Gerber 来源无效")
    nodes=[]; total=0; members=[]
    # Only known manufacturing files, no unrelated files or links copied.
    stack=[p]
    while stack:
        d=stack.pop()
        for f in d.iterdir():
            _require(not f.is_symlink() and not (hasattr(f,"is_junction") and f.is_junction()),"Gerber 目录内存在链接")
            nodes.append(f)
            _require(len(nodes)<=4096,"Gerber 目录条目超限")
            if f.is_dir(): stack.append(f);continue
            if not (is_supported(f) or is_jlc_cam_bare_name(f) or f.suffix.lower() in {".gm",".extrep",".drr",".ldp",".gpt",".gpb",".rul",".gbrjob"}):continue
            rel=f.relative_to(p)
            if f.suffix.lower()==".kicad_pcb":continue
            t,e=_snapshot_file(f,folder/rel.parent,MAX_CAM)
            total+=e["bytes"];_require(total<=256*1024*1024,"Gerber 目录内容超限")
            members.append({"name":rel.as_posix(),"sha256":e["sha256"],"bytes":e["bytes"]})
    _require(bool(members),"目录没有可解析制造文件")
    _require(len({str(PurePosixPath(m["name"]).parent) for m in members
                  if is_supported(Path(m["name"])) or is_jlc_cam_bare_name(Path(m["name"]))})<=1,
             "目录内多组制造文件，请选择单一产品版本目录")
    members.sort(key=lambda r:r["name"])
    digest=sha256(json.dumps(members,sort_keys=True,ensure_ascii=True,separators=(",",":")).encode()).hexdigest()
    return folder,{"file":p.name,"bytes":total,"sha256":digest,"members":members,"hash_kind":"canonical_manifest"}

def _snapshot(paths,t):
    gp,ge=_cam_snapshot(paths["gerber"],t/"gerber")
    bp,be=_snapshot_file(paths["bom"],t/"bom",MAX_BOM,{".csv",".tsv",".xlsx"})
    cp,ce=_snapshot_file(paths["cpl"],t/"cpl",MAX_BOM,{".csv",".tsv",".txt",".xlsx"})
    return {"gerber":gp,"bom":bp,"cpl":cp},{"gerber":ge,"bom":be,"cpl":ce}

_MATERIAL_ALIASES=("\u96f6\u4ef6\uff08\u539f\u6750\u6599\uff09\u7f16\u7801","\u96f6\u4ef6\u7f16\u7801","\u539f\u6750\u6599\u7f16\u7801")
_DESCRIPTION_ALIASES=("\u96f6\u4ef6\uff08\u539f\u6750\u6599\uff09\u63cf\u8ff0","\u96f6\u4ef6\u63cf\u8ff0","\u539f\u6750\u6599\u63cf\u8ff0")


def _adapt_xlsx(path, folder, kind, unit):
    """A local, deterministic temporary CSV bridge; native WaveCAM validates
    and parses the resulting table. Keep original row numbers and original file
    SHA in the report. Never transform coordinates, side or angle here."""
    if path.suffix.lower()!=".xlsx":return path,None
    from clearcam import dfm_bom as native
    from clearcam.dfm_source_association import _cols
    from openpyxl import load_workbook
    import csv
    import re
    with zipfile.ZipFile(path) as z:
        infos=z.infolist()
        _require(len(infos)<=1024 and sum(i.file_size for i in infos)<=32*1024*1024,"Excel archive exceeds bound")
        for i in infos:
            if i.filename.endswith((".xml",".rels")):
                _require(not re.search(rb"<!\s*(DOCTYPE|ENTITY)",z.read(i).replace(b"\0",b""),re.I),"Unsafe Excel XML")
    aliases={k:{native._header(v) for v in vals} for k,vals in {
        "ref":("Ref","RefDes","Designator","Reference"),
        "x":("PosX","Mid X","Center X","Center X mm","X mm","Mid X mm","Center X mil","X mil","Mid X mil","Center X inch","X inch"),
        "y":("PosY","Mid Y","Center Y","Center Y mm","Y mm","Mid Y mm","Center Y mil","Y mil","Mid Y mil","Center Y inch","Y inch"),
        "angle":("Rot","Rotation","Board CCW Deg","Rotation Deg"),
        "side":("Side","Layer")}.items()}
    book=load_workbook(path,read_only=True,data_only=True,keep_links=False)
    try:
        _require(len(book.worksheets)<=20,"Too many worksheets")
        candidates=[]
        for sheet in book.worksheets:
            if sheet.sheet_state!="visible":continue
            for n,row in enumerate(sheet.iter_rows(max_row=30,max_col=native.MAX_COLS,values_only=True),1):
                if kind=="bom":
                    if native._columns(row).get("refs"):candidates.append((sheet,n,row));break
                elif {"ref","x","y","angle","side"}<=set(_cols(row,aliases)):
                    candidates.append((sheet,n,row));break
        _require(len(candidates)==1,"Excel must contain one visible unambiguous input table")
        sheet,n,header=candidates[0]
        limit=native.MAX_ROWS if kind=="bom" else 30000
        _require((sheet.max_row or 0)<=limit and (sheet.max_column or 0)<=native.MAX_COLS,"Excel table exceeds bounds")
        if kind=="bom":
            changes={i:"Material Code" for i,v in enumerate(header) if native._header(v) in {native._header(x) for x in _MATERIAL_ALIASES}}
            if not changes:return path,None
            _require(not native._columns(header).get("material") and len(changes)==1,"Ambiguous BOM material columns")
        else:
            changes={}
        if sheet.max_row is None or sheet.max_column is None:sheet.reset_dimensions()
        target=folder/(kind+".csv")
        with target.open("x",encoding="utf-8",newline="") as f:
            writer=csv.writer(f)
            for number,row in enumerate(sheet.iter_rows(max_row=min(sheet.max_row or limit+1,limit+1),
                                                         max_col=native.MAX_COLS,values_only=True),1):
                if number>limit:
                    _require(not any(v is not None for v in row),"Excel table exceeds rows limit")
                    break
                if number<n:writer.writerow([]);continue
                row=list(row)
                if number==n:
                    for i,label in changes.items():row[i]=label
                writer.writerow(row)
        return target,{"source_sheet":sheet.title,"header_row":n,"source_columns":[
            {"column_number":i+1,"column":str(v),"parser_column":changes.get(i,str(v))}
            for i,v in enumerate(header) if v is not None],
            "method":"local_xlsx_csv_bridge_no_coordinate_transform"}
    finally:book.close()


def _explicit_comment_dnp(value):
    """Only affirmative exact DNP token or standard-build suffix, not prose."""
    import re, unicodedata
    text=unicodedata.normalize("NFKC",str(value or "")).strip()
    if re.fullmatch(r"DNP(?:\s*\(standard build\))?",text,re.I):
        return True
    # Build export convention uses a separated suffix, not free prose.
    match=re.fullmatch(r"(.+?) {2,}DNP\s*\(standard build\)",text,re.I)
    return bool(match and not re.search(r"\b(?:not|no|never|maybe|option|optional|possible|unless|except)\b|[?]",match[1],re.I))


def _bom_metadata(path, bom):
    """Read original columns only, after WaveCAM validated the exact file.
    Reuse its header recognition and row-number semantics; do not parse refs,
    quantities or assembly status a second time.
    """
    from clearcam import dfm_bom as native
    import csv
    import io
    aliases = dict(native.ALIASES)
    aliases["material"]=aliases["material"]|{native._header(x) for x in _MATERIAL_ALIASES}
    aliases.update({
        "description": {native._header(x) for x in (
            "Description", "Part Description", "Material Description",
            "Item Description", "Component Description", "Specification Name",
            "\u7269\u6599\u63cf\u8ff0", "\u7269\u6599\u8bf4\u660e", "\u89c4\u683c\u540d\u79f0", "\u5668\u4ef6\u63cf\u8ff0", "\u63cf\u8ff0")},
        "value": {native._header(x) for x in ("Value", "Component Value", "\u5143\u4ef6\u503c", "\u53c2\u6570\u503c")},
        "footprint": {native._header(x) for x in ("Footprint", "PCB Footprint", "\u5c01\u88c5", "\u5c01\u88c5\u540d\u79f0")},
    })
    aliases["description"] |= {native._header(x) for x in _DESCRIPTION_ALIASES}
    aliases["process"]={native._header(x) for x in ("Process","Operation","\u5de5\u5e8f")}
    aliases["quota"]={native._header(x) for x in ("\u6750\u6599\u5b9a\u989d",)}
    aliases["measure_unit"]={native._header(x) for x in ("\u8ba1\u91cf\u5355\u4f4d",)}
    aliases["alternate_group"]={native._header(x) for x in ("\u66ff\u4ee3\u9879\u76ee\u7ec4",)}
    keys = ("material","mpn","sku","description","value","footprint","qty","process","quota","measure_unit","alternate_group")
    optional={"comment":("Comment",),"supplier_sku":("JLCPCB Part #","JLCPCB Part Number"),"brand":("Brand","品牌"),"drawing":("Drawing Number","Drawing No","图号","零部件图号"),"remarks":("Remarks","Remark","备注")}
    aliases.update({k:{native._header(x) for x in names} for k,names in optional.items()})
    wanted = {n for _, nums in bom.index.values() for n in nums}
    def capture(lines, sheet):
        # Native _peek uses the exact same first-valid header as read_bom.
        match = native._peek(lines)
        _require(match is not None, "BOM metadata header not found")
        number,_=match
        original=next(row for n,row in lines if n==number)
        columns={key:[(i,str(label)) for i,label in enumerate(original)
                     if native._header(label) in aliases[key]] for key in keys+tuple(optional)}
        # Optional fields do not change the historical report if columns are absent.
        columns={k:v for k,v in columns.items() if k in keys or v}
        def raw_value(row,i):
            v=row[i] if i<len(row) else None
            return None if v is None or not str(v).strip() else str(v)
        return {n:{"source_row":n,"sheet":sheet,"header_row":number,
                   "fields":{key:[{"column":label,"column_number":i+1,"raw":raw_value(row,i)}
                                   for i,label in cols] for key,cols in columns.items()}}
                for n,row in lines if n>number and (n in wanted or any(raw_value(row,i) is not None for i,_ in columns["material"]))}
    if path.suffix.lower() in {".csv",".tsv"}:
        raw=path.read_bytes()
        encs=("utf-16","utf-8-sig","gb18030") if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else ("utf-8-sig","gb18030","cp1252")
        for enc in encs:
            try:
                decoded=raw.decode(enc);break
            except UnicodeDecodeError:continue
        else:raise ValueError("BOM metadata encoding not recognized")
        for delimiter in (",","\t",";"):
            lines=list(enumerate(csv.reader(io.StringIO(decoded),delimiter=delimiter),1))
            # The native reader validates limits and rejects before trying a
            # later delimiter; use the same first recognized header.
            if native._peek(lines):
                return capture(lines,None)
        raise ValueError("BOM metadata header not found")
    from openpyxl import load_workbook
    book=load_workbook(path,read_only=True,data_only=True,keep_links=False)
    try:
        candidates=[sh for sh in book.worksheets if sh.sheet_state=="visible" and
                    native._peek(list(enumerate(sh.iter_rows(max_row=30,max_col=native.MAX_COLS,values_only=True),1)))]
        _require(len(candidates)==1,"BOM metadata sheet ambiguous")
        sheet=candidates[0]
        if sheet.max_row is None or sheet.max_column is None:sheet.reset_dimensions()
        lines=list(enumerate(sheet.iter_rows(max_row=min(sheet.max_row or native.MAX_ROWS,native.MAX_ROWS),max_col=native.MAX_COLS,values_only=True),1))
        return capture(lines,sheet.title)
    finally:book.close()


def _sop_native_parsers():
    """Isolated SOP-only extension of explicit designator syntax.

    Reuse the WaveCAM function bodies/readers with private global namespaces;
    never patch either imported module or modify WaveCAM on disk. The extended
    reference syntax allows bounded alphabetic prefixes separated by
    underscores, ending in a numeric instance (e.g. TB_PWR1). It does not
    parse remarks, SKU, package or arbitrary identifiers as references.
    """
    import re
    from types import FunctionType
    from clearcam import dfm_bom as native_bom
    from types import SimpleNamespace
    ref=re.compile(r"(?:"+native_bom.REF.pattern+r"|[A-Z]{1,12}(?:_[A-Z]{1,12}){1,3}[0-9]{1,10}[A-Z]{0,8})")
    def isolate(module,overrides):
        ns=dict(vars(module))
        for name,value in vars(module).items():
            if isinstance(value,FunctionType) and value.__globals__ is vars(module):
                local=FunctionType(value.__code__,ns,name,value.__defaults__,value.__closure__)
                local.__kwdefaults__=value.__kwdefaults__
                local.__annotations__=value.__annotations__
                ns[name]=local
        ns.update(overrides)
        return ns
    bom=isolate(native_bom,{"REF":ref})
    original_validate=bom["_validate"]
    def validate_comment_status(lines,header,cols):
        # Preserve native parser duplicate/quantity/status rules; only the
        # single exact Comment column can provide fallback build DNP evidence.
        records=list(lines)
        labels=next(row for n,row in records if n==header)
        comment=[i for i,v in enumerate(labels) if native_bom._header(v)=="comment"]
        if len(comment)!=1 or not any(n>header and comment[0]<len(row) and _explicit_comment_dnp(row[comment[0]]) for n,row in records):
            return original_validate(records,header,cols)
        if any(len(v)>1 for v in cols.values()):
            return original_validate(records,header,cols)
        newcols={k:list(v) for k,v in cols.items()}
        di=newcols.get("dnp",[max(len(row) for _,row in records)])[0]
        newcols["dnp"]=[di]
        transformed=[]
        for n,row in records:
            data=list(row)
            if n>header and comment[0]<len(data) and _explicit_comment_dnp(data[comment[0]]):
                data.extend([None]*max(0,di+1-len(data)))
                status=native_bom._header(data[di])
                data[di]="yes" if not status or status in native_bom.DNP|native_bom.YES else "conflicting_comment_dnp"
            transformed.append((n,data))
        return original_validate(transformed,header,newcols)
    bom["_validate"]=validate_comment_status
    return SimpleNamespace(**bom)

def _from_snapshot(paths,source_files,opts):
    from ..direct_sources import inventory
    return inventory(paths,source_files,opts)


def import_manufacturing(gerber,bom,cpl,*,unit,same_revision=False,frame=None,declared_revision=None,gerber_scope=None,cpl_scope=None):
    """Import all three actual files; no CAD search and no network.
    User-confirmed coordinate convention is not evidence of exact physical orientation."""
    _require(unit in {"mm","mil","inch"},"明确选择 CPL 坐标单位")
    _require(frame in {None,FRAME},"不支持所选坐标约定")
    _require(declared_revision is None or isinstance(declared_revision,str) and len(declared_revision)<=160,"版本字段无效")
    _require(gerber_scope in {None,"single","panel"} and cpl_scope in {None,"single","panel"},"Invalid board scope")
    opts=dict(unit=unit,frame=frame,same_revision=same_revision is True,declared_revision=declared_revision or None,gerber_scope=gerber_scope,cpl_scope=cpl_scope)
    original={"gerber":_plain(gerber),"bom":_plain(bom),"cpl":_plain(cpl)}
    with TemporaryDirectory(prefix="sop_local_import_") as tmp:
        paths,sources=_snapshot(original,Path(tmp))
        board,report=_from_snapshot(paths,sources,opts)
    return GenericImport(board,report,original,opts)

def save_report(result,path):
    p=Path(path)
    _require(p.suffix.lower()==".json","审查报告请保存为 JSON")
    with p.open("x",encoding="utf-8") as f:json.dump(result.report,f,ensure_ascii=False,indent=2,allow_nan=False)

def _legacy_optional_metadata(fresh, expected):
    """Allow exact legacy v2 evidence projection only after original bytes are re-read."""
    from copy import deepcopy
    fresh=deepcopy(fresh)
    optional=("brand","drawing","remarks")
    def trim_record(new,old):
        for k in optional:
            if k not in old.get("fields",{}):new.get("fields",{}).pop(k,None)
    for ref,row in fresh.get("rows",{}).items():
        b=row.get("bom");old=(expected.get("rows",{}).get(ref,{}) or {}).get("bom")
        if not b or not old:continue
        for k in optional:
            if k not in old:b.pop(k,None)
        for new,prev in zip(b.get("source_records",[]),old.get("source_records",[])):trim_record(new,prev)
    for new,prev in zip(fresh.get("bom_nonplacement_records",[]),expected.get("bom_nonplacement_records",[])):trim_record(new,prev)
    return fresh


def save_product_bundle(result,path):
    """Re-verify source bytes, save originals + audit + coordinate contract locally.
    No overwrite. Use load_product_bundle() to reconstruct board and evidence."""
    p=Path(path)
    _require(p.suffix.lower()==".zip","产品资料包请选择 ZIP")
    if result._payload:
        with p.open("xb") as f:f.write(result._payload)
        return
    with TemporaryDirectory(prefix="sop_product_export_") as tmp:
        snap=Path(tmp)
        paths,sources=_snapshot(result._paths,snap)
        _require(sources==result.report["sources"],"源文件已变化，请重新导入产品资料")
        # Manifest recomputed, original files bound to previously parsed evidence.
        _,verified=_from_snapshot(paths,sources,result._options)
        if _canonical(verified)!=_canonical(result.report):verified=_legacy_optional_metadata(verified,result.report)
        _require(_canonical(verified)==_canonical(result.report),"资料证据已变化，请重新导入")
        manifest={"schema":"pcba-sop/product-bundle/1","options":result._options,"report":verified,
                  "gerber_is_directory":paths["gerber"].is_dir()}
        with p.open("xb") as stream,zipfile.ZipFile(stream,"w",zipfile.ZIP_DEFLATED) as out:
            out.writestr("manifest.json",_canonical(manifest))
            for file in snap.rglob("*"):
                if file.is_file():out.write(file,file.relative_to(snap).as_posix())

def _canonical(payload):
    return json.dumps(payload,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")

def load_product_bundle(path):
    """Only exported bundle format; bounded, traversal-safe and re-audited."""
    p=_plain(path)
    _require(p.is_file() and p.suffix.lower()==".zip" and p.stat().st_size<=MAX_BUNDLE,"产品资料包不支持")
    raw=p.read_bytes()
    from io import BytesIO
    with TemporaryDirectory(prefix="sop_product_reload_") as tmp,zipfile.ZipFile(BytesIO(raw)) as archive:
        t=Path(tmp)
        infos=archive.infolist()
        _require(len(infos)<=4100 and sum(x.file_size for x in infos)<=MAX_BUNDLE,"产品资料包解压超限")
        seen=set()
        for info in infos:
            rel=PurePosixPath(info.filename)
            _require(not info.is_dir() and not rel.is_absolute() and rel.parts and
                     all(q not in {"..","."} and not q.endswith(("."," ")) and not getattr(os.path,"isreserved",lambda _:False)(q) and not any(c in q for c in ':\\<>|?"*') for q in rel.parts) and
                     (rel.name=="manifest.json" and len(rel.parts)==1 or rel.parts[0] in {"gerber","bom","cpl"}),"非法资料包路径")
            key=info.filename.casefold();_require(key not in seen,"重复资料包成员");seen.add(key)
            dest=t.joinpath(*rel.parts);dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open("xb") as target:target.write(archive.read(info))
        m=json.loads((t/"manifest.json").read_bytes())
        _require(m["schema"]=="pcba-sop/product-bundle/1","资料包架构不符")
        r=m["report"];opts=m["options"];s=r["sources"]
        _require(r.get("bom_metadata_version")==2,"旧版产品资料包缺少 BOM 原始列证据，请重新导入三份源文件")
        names={}
        for k in ("gerber","bom","cpl"):
            f=s[k]["file"];_require(Path(f).name==f and f not in {".",".."} and ":" not in f,"非法来源名称")
            names[k]=t/k if k=="gerber" and m["gerber_is_directory"] else t/k/f
        # Directory snapshot names are original directory name, not staging folder.
        # Preserve original display name by staging under that exact basename.
        if m["gerber_is_directory"]:
            original=t/"named-directory"/s["gerber"]["file"]
            original.parent.mkdir()
            names["gerber"].rename(original);names["gerber"]=original
        with TemporaryDirectory(prefix="sop_product_resnapshot_") as tmp2:
            sp,verified=_snapshot(names,Path(tmp2))
            _require(verified==s,"资料包来源摘要不符")
            _require(opts["frame"] in {None,FRAME} and opts["unit"] in {"mm","mil","inch"},"资料包坐标约定不支持")
            _require(opts.get("gerber_scope") in {None,"single","panel"} and opts.get("cpl_scope") in {None,"single","panel"},"Invalid board scope")
            board,fresh=_from_snapshot(sp,verified,opts)
            if _canonical(fresh)!=_canonical(r):fresh=_legacy_optional_metadata(fresh,r)
            _require(_canonical(fresh)==_canonical(r),"资料包审查证据不符，或解析器已变化")
    return GenericImport(board,fresh,{},opts,raw)

