"""Offline assembly BOM preflight. No footprint, coordinate or placement inference."""
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
import io
from pathlib import Path
import re
import unicodedata
from zipfile import ZipFile

MAX_FILE = 8 * 1024 * 1024
MAX_ROWS = 10000
MAX_REFS = 50000
MAX_COLS = 128
REF = re.compile(r"[A-Z]{1,12}[0-9]{1,10}[A-Z]{0,8}(?:[._-][A-Z0-9]{1,12})?")
RANGE = re.compile(r"([A-Z]{1,12})([0-9]{1,8})\s*[-–~至]\s*(?:([A-Z]{1,12}))?([0-9]{1,8})")

def _header(value):
    return re.sub(r"[^\w\u3400-\u9fff]|_", "", unicodedata.normalize("NFKC", str("" if value is None else value)).casefold())

ALIASES = {k: {_header(x) for x in v} for k,v in {
    "material": ("物料编码","物料编号","物料号","料号","SAP编码","SAP物料号","Material Code","Material Number","Item Code"),
    "mpn": ("MPN","Manufacturer Part Number","Manufacturer Part","制造商料号","厂家料号","厂商料号"),
    "sku": ("LCSC","LCSC Part #","LCSC Part Number"),
    "refs": ("位号","元件位号","PCB位号","位置号","器件位号","参考标识","设计位号","贴装位号","Ref","Refs","RefDes",
             "Designator","Designators","Reference","References","Reference Designator","Reference Designators"),
    "qty": ("数量","Qty","Quantity","用量","单板用量","单板数量","每板用量","BOM数量","QTY per PCB","Qty/Board"),
    "dnp": ("DNP","DNI","DNF","Do Not Populate","Do Not Fit","不装","不贴","不装件"),
    "status": ("贴装状态","装配状态","是否贴装","是否装配","Populate","Fitted","Mount","Fit","装配","贴装"),
}.items()}
DNP = {"dnp","dni","dnf","nofit","notfitted","donotpopulate","donotfit","不装","不贴","不装件","不贴装","不装配","空贴"}
YES = {"是","yes","y","true","1"}
NO = {"否","no","n","false","0"}
FITTED = {"fitted","populate","fit","装配","贴装","装","贴"}

class BomError(ValueError):
    pass

@dataclass
class BomResult:
    lines: int
    fitted: int
    dnp: int
    issues: tuple
    notes: tuple
    # Local only. The quantity check's default "normal" is not placement evidence.
    index: dict[str, tuple[str, tuple[int, ...]]] = field(default_factory=dict, repr=False)
    materials: dict[str, str] = field(default_factory=dict, repr=False)
    duplicate_refs: frozenset[str] = field(default_factory=frozenset, repr=False)
    mpns: dict[str, str] = field(default_factory=dict, repr=False)
    skus: dict[str, str] = field(default_factory=dict, repr=False)


def _columns(line):
    found = defaultdict(list)
    for i,v in enumerate(line):
        h = _header(v)
        for k,aliases in ALIASES.items():
            if h in aliases:
                found[k].append(i)
    return found


def _peek(lines):
    for i,(rownum,line) in enumerate(lines):
        if i >= 30:
            break
        cols = _columns(line)
        if cols.get("refs"):
            return rownum, cols
    return None


def _extract_refs(text):
    text = unicodedata.normalize("NFKC", str(text or "")).upper().strip()
    if len(text)>4000:
        raise BomError("单个 BOM 位号单元格过长，请拆行。")
    text = re.sub(r"\s*([-–~至])\s*",r"\1",text)
    refs=[]
    bad=0
    for token in filter(None,re.split(r"[,;、/\s]+",text)):
        match = RANGE.fullmatch(token)
        if match:
            prefix,x,right,y = match.groups()
            start,end=int(x),int(y)
            if (right and right!=prefix) or not 0<=end-start<=499:
                bad+=1
                continue
            if (x.startswith("0") or y.startswith("0")) and len(x)!=len(y):
                bad+=1
                continue
            pad=len(x) if x.startswith("0") and len(x)>1 else 0
            refs.extend(prefix+str(n).zfill(pad) for n in range(start,end+1))
        elif REF.fullmatch(token):
            refs.append(token)
        else:
            bad+=1
        if len(refs)>5000:
            raise BomError("单行展开后位号过多，请拆行。")
    return refs,bad


def _validate(lines, header, cols):
    if any(len(v)>1 for v in cols.values()):
        raise BomError("检测到重复的位号、数量或状态列，请每种只保留一列。")
    idx={k:v[0] for k,v in cols.items()}
    occurrences=defaultdict(list)
    counts=Counter()
    findings=[]
    total=0
    omitted=0
    codes={}
    mpns={}
    skus={}
    def issue(status, row, detail):
        nonlocal omitted
        if len(findings)<250:
            findings.append((status,row,detail))
        else:
            omitted+=1
    def val(line,k):
        i=idx.get(k)
        return line[i] if i is not None and i<len(line) else None
    for number,line in lines:
        if number<=header or not any(v is not None and str(v).strip() for v in line):
            continue
        counts["lines"]+=1
        refs,bad=_extract_refs(val(line,"refs"))
        total+=len(refs)
        if total>MAX_REFS:
            raise BomError(f"BOM 展开后超过 {MAX_REFS} 个位号。")
        if not refs:
            issue("待复核",number,"无可识别位号；若为耗材或非板载项，可人工排除。")
        if bad:
            issue("待复核",number,f"{bad} 个位号写法未识别，未用于数量核对。")
        state=_header(val(line,"status"))
        dnp=_header(val(line,"dnp"))
        off=(state in DNP|NO or dnp in DNP|YES)
        on=(state in FITTED|YES or dnp in NO)
        if (off and on) or (state and state not in DNP|NO|YES|FITTED) or (dnp and dnp not in DNP|YES|NO):
            issue("待复核",number,"贴装状态不明确或互相冲突，请核对装配版本。")
            kind="unknown"
        else:
            kind="dnp" if off else "normal"
        expected = kind if off or on else "unknown"
        raw_code=val(line,"material")
        if type(raw_code) is int: raw_code=str(raw_code)
        code=str(raw_code).strip() if isinstance(raw_code,str) else ""
        if len(code)>80 or not code.isprintable():code=""
        codes[number]=code
        for key, dest in (("mpn",mpns),("sku",skus)):
            if key in idx:
                value=val(line,key)
                value=str(value).strip() if value is not None else ""
                dest[number]=value if len(value)<=256 and value.isprintable() else ""
        for ref in refs:
            occurrences[ref].append((number, kind, expected))
        q=val(line,"qty")
        if kind=="normal" and refs and not bad and q is not None and str(q).strip():
            numeric=unicodedata.normalize("NFKC",str(q)).strip()
            if not re.fullmatch(r"\d{1,7}(?:\.0+)?",numeric):
                issue("待复核",number,"数量不是可核对的非负整数。")
            elif int(float(numeric))!=len(set(refs)):
                issue("待复核",number,f"数量 {int(float(numeric))}，但可识别的不重复位号有 {len(set(refs))} 个。")
    if not counts["lines"]:
        raise BomError("BOM 只有表头，没有明细。")
    index = {}
    for ref,items in sorted(occurrences.items()):
        number=items[0][0]
        states={x[1] for x in items}
        row_numbers = tuple(dict.fromkeys(x[0] for x in items))
        # Repeated refs may belong to different variants, even if their flags agree.
        index[ref] = (items[0][2] if len(items) == 1 else "unknown", row_numbers)
        if len(items)>1:
            linestring="、".join(map(str, row_numbers[:8]))
            issue("待复核",number,f"位号 {ref} 重复（BOM 行 {linestring}）；请核对是否为替代料或不同装配版本。")
        if {"normal","dnp"} <= states:
            issue("待复核",number,f"位号 {ref} 同时被列为装配和不装，请核对版本。")
        if states=={"dnp"}: counts["dnp"]+=1
        elif states=={"normal"}: counts["normal"]+=1
    notes=[]
    if "qty" not in idx:
        notes.append("未识别数量列，未检查单板用量。")
    if "dnp" not in idx and "status" not in idx:
        notes.append("未识别不装/装配状态列，不能验证 DNP 标记。")
    if omitted:
        notes.append(f"明细仅列前 250 条，另有 {omitted} 条待复核。")
    materials={ref:codes[rows[0]] for ref,(_,rows) in index.items() if len(rows)==1 and len(occurrences[ref])==1 and codes.get(rows[0])}
    def metadata(values):
        return {ref: values[rows[0]] for ref,(_,rows) in index.items() if len(rows)==1 and len(occurrences[ref])==1 and rows[0] in values}
    return BomResult(counts["lines"],counts["normal"],counts["dnp"],tuple(findings),tuple(notes),index,materials,
                     frozenset(ref for ref,items in occurrences.items() if len(items)>1),metadata(mpns),metadata(skus))


def _csv_rows(path):
    raw=path.read_bytes()
    for encoding in ("utf-16","utf-8-sig","gb18030") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig","gb18030","cp1252"):
        try:
            text=raw.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise BomError("无法解码 BOM。请保存为 UTF-8 CSV 或 Excel 工作簿。")
    if "\0" in text:
        raise BomError("BOM 含无效字符。")
    for delimiter in (",","\t",";"):
        reader=csv.reader(io.StringIO(text),delimiter=delimiter)
        lines=[]
        for i,row in enumerate(reader,1):
            if i>MAX_ROWS or len(row)>MAX_COLS:
                raise BomError(f"BOM 最多支持 {MAX_ROWS} 行、{MAX_COLS} 列。")
            lines.append((i,row))
        match=_peek(lines)
        if match:
            return _validate(lines,*match)
    raise BomError("未找到位号列（如「位号」或 RefDes）。")


def read_bom(path):
    path=Path(path)
    if path.stat().st_size>MAX_FILE:
        raise BomError("BOM 最大支持 8 MiB。")
    if path.suffix.lower() in {".csv",".tsv"}:
        return _csv_rows(path)
    if path.suffix.lower()!=".xlsx":
        raise BomError("仅支持 .xlsx、.csv 和 .tsv。旧版 .xls 请另存为 .xlsx。")
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise BomError("此环境未安装 Excel 读取组件。可将 BOM 另存为 UTF-8 CSV 后导入。") from None
    try:
        with ZipFile(path) as archive:
            infos=archive.infolist()
            if len(infos)>1024 or sum(n.file_size for n in infos)>32*1024*1024:
                raise BomError("Excel 解压后的内容过大。请只保留 BOM 表。")
            for entry in infos:
                if entry.filename.endswith((".xml",".rels")):
                    xml=archive.read(entry)
                    if re.search(rb"<!\s*(DOCTYPE|ENTITY)",xml.replace(b"\0",b""),re.I):
                        raise BomError("Excel 含不支持的 XML 声明。")
        book=load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            if len(book.worksheets)>20:
                raise BomError("工作表过多。请只保留需要评审的 BOM 表。")
            candidates=[]
            for sheet in book.worksheets:
                if sheet.sheet_state!="visible":
                    continue
                preview=list(enumerate(sheet.iter_rows(max_row=30,max_col=MAX_COLS,values_only=True),1))
                match=_peek(preview)
                if match:
                    candidates.append((sheet,match))
            if len(candidates)!=1:
                raise BomError("请保留一张含位号列的可见 BOM 表；也可将目标表单独另存为 CSV。")
            sheet,match=candidates[0]
            if ((sheet.max_row or 0)>MAX_ROWS or (sheet.max_column or 0)>MAX_COLS):
                raise BomError(f"BOM 最多支持 {MAX_ROWS} 行、{MAX_COLS} 列。")
            if sheet.max_row is None or sheet.max_column is None:
                sheet.reset_dimensions()
            lines=enumerate(sheet.iter_rows(max_row=MAX_ROWS+1,max_col=MAX_COLS,values_only=True),1)
            def bounded():
                for number,row in lines:
                    if number>MAX_ROWS:
                        if any(v is not None for v in row):
                            raise BomError(f"BOM 最多支持 {MAX_ROWS} 行。")
                        break
                    yield number,row
            return _validate(bounded(),*match)
        finally:
            book.close()
    except BomError:
        raise
    except Exception:
        raise BomError("无法读取此 Excel 工作簿，请另存为常规 .xlsx 或 UTF-8 CSV 后重试。") from None


def review_rows(result):
    def row(status, detail):
        return (status,"BOM 资料核对",None,None,"",None,None,"",detail,"本地 BOM","","装配资料")
    notes = (f"{result.lines} 条明细，{result.fitted} 个列为装配的唯一位号，{result.dnp} 个明确不装位号。"
             "未核对实际板上位号或焊盘，不影响裸板几何结果。")
    yield row("资料补充",notes)
    for status,number,detail in result.issues:
        yield row(status,f"BOM 第 {number} 行：{detail}")
    for note in result.notes:
        yield row("待复核",note)
