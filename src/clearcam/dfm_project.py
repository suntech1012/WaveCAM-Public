"""Version-scoped local assembly association for PCBA review; no guessed values."""
from collections import Counter
import csv,math,io,re
from pathlib import Path
from dataclasses import dataclass,field
from zipfile import ZipFile

from .dfm_bom import read_bom, _header, BomError
MAX_BYTES=8*1024*1024
MAX_ROWS=30000
ALIASES={k:{_header(x) for x in v} for k,v in {
 "code":("物料编码","料号","物料编号","编号","Material Code","Material Number"),
 "sku":("LCSC","LCSC SKU","LCSC Part #","LCSC Part Number"),
 "mpn":("MPN","Manufacturer Part Number","制造商料号","厂家料号","厂商料号"),
 "spec_source":("Source","Specification Source","规格来源","证据来源"),
 "width":("Body Width mm","本体宽度mm","封装宽度mm"),
 "length":("Body Length mm","本体长度mm","封装长度mm"),
 "height":("Body Height mm","本体高度mm","封装高度mm","Z Height mm"),
 "mount":("安装类型","安装方式","Mount Type","Mount"),
 "family":("器件类别","器件类型","Family"),
 "ref":("位号","Designator","RefDes","Reference"),
 "x":("Center X mm","中心Xmm","Board X mm"),
 "y":("Center Y mm","中心Ymm","Board Y mm"),
 "angle":("Board CCW Deg","板面逆时针角度","Rotation Top View Deg"),
 "side":("Side","装配面","Board Side"),
 "pin":("Pin","引脚编号","焊盘编号"),
 "pin_count":("Electrical Pin Count","电气引脚数"),
 "assembly_method":("Assembly Method","贴装方式"),
 "wave_class":("Wave Package Class","波峰焊封装类别"),
 "small_two_terminal":("Small Two Terminal","0603及以下两端器件"),
 "bga":("BGA Package","是否BGA封装"),
 "moisture":("Moisture Sensitive","是否潮敏器件"),
}.items()}
MOUNT={"SMT":"SMT","SMD":"SMT","SMD/SMT":"SMT","DIP":"DIP","THT":"DIP","THROUGH HOLE":"DIP","PC PIN":"DIP","AXIAL":"DIP","贴片":"SMT","插件":"DIP"}
FAMILY_CN={"电阻":"RESISTOR","片式电阻":"RESISTOR","陶瓷电容":"MLCC","电解电容":"ELECTROLYTIC","连接器":"CONNECTOR","压敏电阻":"VARISTOR","晶振":"CRYSTAL","玻封二极管":"GLASS_DIODE","二极管":"DIODE","电感":"INDUCTOR","继电器":"RELAY","变压器":"TRANSFORMER","端子":"TERMINAL","集成电路":"IC","三极管":"TRANSISTOR","开关":"SWITCH","保险丝":"FUSE","薄膜电容":"FILM_CAPACITOR"}
FAMILY={"BGA","MLCC","CONNECTOR","VARISTOR","ELECTROLYTIC","RESISTOR","GLASS_DIODE","CRYSTAL","DIODE","LED","IC","TRANSISTOR","INDUCTOR","FUSE","RELAY","SWITCH","TERMINAL","FILM_CAPACITOR","TRANSFORMER"}
def material_code(x):
 if type(x) is int:x=str(x)
 if not isinstance(x,str):return ""
 x=x.strip()
 return x if 0<len(x)<=80 and x.isprintable() else ""
def finite(x,positive=False):
 if type(x) is bool:raise ValueError("invalid numeric")
 v=float(x)
 if not math.isfinite(v) or abs(v)>1e5 or positive and v<=0:raise ValueError("invalid numeric")
 return v
def read_rows(path,required,optional=(),*,wanted_codes=None,filter_key="code"):
 p=Path(path)
 byte_limit=MAX_BYTES if wanted_codes is None else 64*1024*1024
 row_limit=MAX_ROWS if wanted_codes is None else 250000
 if p.stat().st_size>byte_limit:raise ValueError("资料过大")
 def columns(row):
  cols={}
  for key in required:
   hits=[i for i,x in enumerate(row) if _header(x) in ALIASES[key]]
   if len(hits)!=1:return None
   cols[key]=hits[0]
  for key in optional:
   hits=[i for i,x in enumerate(row) if _header(x) in ALIASES[key]]
   if len(hits)>1:raise ValueError("可选字段表头重复")
   if hits:cols[key]=hits[0]
  if len(set(cols.values()))!=len(cols):return None
  return cols
 def parse(rows):
  head=None;result=[]
  for i,row in enumerate(rows):
   if i>row_limit:raise ValueError("资料明细过多")
   if len(row)>128:raise ValueError("资料列数超限")
   if head is None:
    if i>=30:return None
    head=columns(row)
    continue
   if any(x is not None and str(x).strip() for x in row):
    rec={k:row[n] if n<len(row) else None for k,n in head.items()}
    if wanted_codes is None or material_code(rec.get(filter_key)) in wanted_codes:result.append(rec)
  return result if head is not None else None
 if p.suffix.lower() in (".csv",".tsv",".txt"):
  raw=p.read_bytes()
  for enc in (("utf-16","utf-8-sig","gb18030") if raw.startswith((b"\xff\xfe",b"\xfe\xff")) else ("utf-8-sig","gb18030")):
   try:data=raw.decode(enc);break
   except UnicodeDecodeError:continue
  else:raise ValueError("无法解码资料")
  for delim in (",","\t",";"):
   result=parse(csv.reader(io.StringIO(data),delimiter=delim))
   if result is not None:return result
  raise ValueError("不能识别必需的明确单位及字段")
 if p.suffix.lower()!=".xlsx":raise ValueError("请选择 CSV、TSV 或 XLSX")
 from openpyxl import load_workbook
 with ZipFile(p) as z:
  infos=z.infolist()
  expanded_limit=32*1024*1024 if wanted_codes is None else 256*1024*1024
  if len(infos)>1024 or sum(x.file_size for x in infos)>expanded_limit:raise ValueError("工作簿过大")
  for x in infos:
   if not x.filename.endswith((".xml",".rels")):continue
   with z.open(x) as xml:
    tail=b""
    while True:
     raw=xml.read(65536)
     if not raw:break
     chunk=tail+raw.replace(b"\0",b"")
     if re.search(rb"<!\s*(DOCTYPE|ENTITY)",chunk,re.I):raise ValueError("不支持的 XML 声明")
     tail=chunk[-128:]
 wb=load_workbook(p,read_only=True,data_only=True,keep_links=False)
 try:
  matches=[]
  for ws in wb.worksheets:
   if ws.sheet_state!="visible":continue
   if (ws.max_row or 0)>row_limit+1 or (ws.max_column or 0)>128:continue
   a=parse(ws.iter_rows(max_row=min(ws.max_row or row_limit+2,row_limit+2),
                        max_col=min(ws.max_column or 128,128),values_only=True))
   if a is not None:matches.append(a)
  if len(matches)!=1:raise ValueError("必须恰有一个符合明确字段的工作表")
  return matches[0]
 finally:wb.close()
@dataclass
class Assembly:
 components:list=field(default_factory=list)
 issues:list=field(default_factory=list)
 fitted:int=0
 coverage:bool=False
 scope_items:list=field(default_factory=list)
 scope_coverage:bool=False
 nominal_scope_items:list=field(default_factory=list)
 nominal_count:int=0
 def evidence(self):
  return {"components":self.components,"assembly_scope":self.scope_items,"nominal_scope":self.nominal_scope_items,
          "coverage":{"components":self.coverage,"assembly_scope":self.scope_coverage}}
def _boolean(v):
 v=str(v if v is not None else "").strip().lower()
 if v in ("yes","true","1","是"):return True
 if v in ("no","false","0","否"):return False
 return None

def _traits(spec):
 mount=MOUNT.get(str(spec.get("mount") or "").strip().upper())
 raw=str(spec.get("family") or "").strip().upper()
 family=FAMILY_CN.get(raw,raw)
 out={}
 if mount:out["mount"]=mount
 if family in FAMILY:out["family"]=family.lower()
 for k in ("bga","moisture","small_two_terminal"):
  v=_boolean(spec.get(k))
  if v is not None:out[k]=v
 # Explicit BGA family is positive evidence; no generic IC/resistor family
 # proves that BGA is absent. Contradiction retains positive evidence.
 if family=="BGA":out["bga"]=True
 return out

def associate(bom,placements,specs,*,confirmed=False,board_bounds=None,identity_kind="code",fitted_only_confirmed=False):
 """Explicit top-view mm coordinates and version confirmation are mandatory."""
 out=Assembly()
 fitted_only=bool(confirmed and fitted_only_confirmed is True and not bom.issues and not bom.duplicate_refs and not bom.dnp)
 if fitted_only_confirmed and not fitted_only:out.issues.append("实装BOM声明与明确不装/重复/异常记录冲突，保留原装配状态")
 refs=Counter(str(x.get("ref") or "").strip().upper() for x in placements)
 if identity_kind not in {"code","sku"}:raise ValueError("unknown material identity kind")
 prm=Counter(material_code(x.get(identity_kind)) for x in specs)
 lookup={material_code(x.get(identity_kind)):x for x in specs if material_code(x.get(identity_kind)) and prm[material_code(x.get(identity_kind))]==1}
 byref={str(x.get("ref") or "").strip().upper():x for x in placements if refs[str(x.get("ref") or "").strip().upper()]==1}
 if not confirmed:out.issues.append("尚未确认资料与当前板同版本、同原点及板顶视角旋转约定")
 if bom.issues:out.issues.append("BOM存在位号/数量/装配状态问题")
 for ref,(state,_) in bom.index.items():
  if state=="dnp":
   # DNP can have a CAD placement record; never count it as fitted.
   continue
  out.nominal_count+=1
  if state=="unknown" and fitted_only:state="normal"
  p=byref.get(ref);raw_code=(bom.skus.get(ref) if identity_kind=="sku" else bom.materials.get(ref))
  spec=lookup.get(raw_code)
  code=raw_code
  if identity_kind=="sku":
   # Source-qualified explicit supplier SKU does not impersonate enterprise material number.
   if not raw_code or not re.fullmatch(r"C[0-9]{1,12}",raw_code):
    spec=None
   if spec is not None:
    mpn=str(spec.get("mpn") or "").strip()
    source=str(spec.get("spec_source") or "").strip()
    if (not mpn or not re.fullmatch(r"https://[^/\s]+/\S+",source)
        or ref in bom.mpns and bom.mpns[ref]!=mpn):
     spec=None
   code="LCSC:"+raw_code if raw_code else None
  if confirmed and code and spec is not None:
   item=dict(ref=ref,material=code,**_traits(spec))
   if identity_kind=="sku":item.update(supplier_sku=raw_code,mpn=mpn,spec_source=source)
   out.nominal_scope_items.append(dict(item,population_state=state))
   if state=="normal":out.scope_items.append(item)
  if state!="normal":
   out.issues.append(f"{ref} 装配状态不明确");continue
  out.fitted+=1
  if not p or not code or not spec:
   out.issues.append(f"{ref} 缺唯一坐标、明确物料编码或规格");continue
  try:
   x,y=finite(p["x"]),finite(p["y"]);a=finite(p["angle"])
   side={"top":"top","toplayer":"top","bottom":"bottom","bottomlayer":"bottom"}.get(_header(p["side"]))
   if side is None:raise ValueError("装配面不明确")
   w,h,z=map(lambda x:finite(x,True),(spec["width"],spec["length"],spec["height"]))
   mount=MOUNT.get(str(spec["mount"]).strip().upper())
   family=str(spec["family"]).strip().upper()
   family=FAMILY_CN.get(family,family)
   if mount is None or family not in FAMILY:raise ValueError("安装类别或器件类别不明确")
   if board_bounds and not(board_bounds.left<=x<=board_bounds.right and board_bounds.bottom<=y<=board_bounds.top):raise ValueError("器件中心位于板图范围外")
  except (KeyError,ValueError,TypeError,OverflowError) as e:
   out.issues.append(f"{ref} 元件资料无效：{e}");continue
  if confirmed:
   record={"ref":ref,"material":code,"xy":[x,y],"rotation":a%360,"side":side,
       "size":[w,h],"height":z,"mount":mount,"family":family.lower()}
   flag=str(spec.get("small_two_terminal") or "").strip().lower()
   if flag in ("yes","true","1","是"):record["small_two_terminal"]=True
   elif flag in ("no","false","0","否"):record["small_two_terminal"]=False
   from .dfm_wave_spacing import PACKAGES
   wave_class=str(spec.get("wave_class") or "").strip().upper()
   if wave_class in PACKAGES:record["wave_class"]=wave_class
   method=str(spec.get("assembly_method") or "").strip().lower()
   if method in ("machine","manual"):record["assembly_method"]=method
   try:
    count=finite(spec.get("pin_count"),True)
    if count.is_integer() and count<=10000:record["pin_count"]=int(count)
   except (ValueError,TypeError,OverflowError):pass
   record.update(_traits(spec))
   if identity_kind=="sku":record.update(supplier_sku=raw_code,mpn=mpn,spec_source=source)
   out.components.append(record)
 for ref in refs:
  if not ref or ref not in bom.index:out.issues.append(f"{ref or '空位号'} 坐标中无法对应BOM")
  elif refs[ref]>1:out.issues.append(f"{ref} 坐标文件位号重复")
 out.coverage=bool(confirmed and out.fitted and len(out.components)==out.fitted and not out.issues)
 # Scope covers identities from explicit BOM state and unique material rows.
 # It does not depend on dimensions, placement existence, or even known traits.
 # Extra/ambiguous placement refs or unknown BOM state invalidate absence.
 out.scope_coverage=bool(confirmed and out.fitted and not bom.issues and
  len(out.scope_items)==out.fitted and all(state in ("normal","dnp") or state=="unknown" and fitted_only for state,_ in bom.index.values())
  and all(ref in bom.index and refs[ref]==1 for ref in refs))
 return out
def load_assembly(bom_path,placement_path,library_path,*,confirmed=False,board_bounds=None,native_unit=None,identity_kind="code",fitted_only_confirmed=False):
 bom=read_bom(bom_path)
 placements=[]
 if placement_path and native_unit:
  from .dfm_source_association import read_native_placement
  for r in read_native_placement(placement_path,native_unit):
   # Invalid records remain in the association, forcing an unresolved
   # component rather than being silently discarded.
   placements.append(dict(ref=r["ref"],x=r.get("x_mm"),y=r.get("y_mm"),
                          angle=r.get("rotation_raw"),side=r.get("side")))
 elif placement_path:
  placements=read_rows(placement_path,("ref","x","y","angle","side"))
 # Material master may be large; store only exact BOM material codes.
 # Duplicate relevant codes remain duplicates and are rejected by associate.
 if identity_kind not in {"code","sku"}:raise ValueError("unknown material identity kind")
 codes={material_code(code) for code in (bom.skus if identity_kind=="sku" else bom.materials).values()}-{""}
 fields=("width","length","height","mount","family","small_two_terminal","wave_class","assembly_method","pin_count","bga","moisture")
 required=("sku","mpn","spec_source") if identity_kind=="sku" else ("code",)
 specs=read_rows(library_path,required,fields,wanted_codes=codes,filter_key=identity_kind)
 return associate(bom,placements,specs,confirmed=confirmed,board_bounds=board_bounds,identity_kind=identity_kind,fitted_only_confirmed=fitted_only_confirmed)


def load_pad_map(path, components, *, confirmed=False, board_bounds=None):
    """Import explicit SMD pad centers in board-top coordinates, never infer pin identity."""
    rows=read_rows(path,("ref","pin","x","y","side"))
    owners={str(c.get("ref") or "").strip().upper(): c for c in components}
    if not confirmed or not components or len(owners)!=len(components) or "" in owners:
        raise ValueError("须先关联同版本的唯一器件清单并确认坐标原点")
    found=[];seen=set();locations=set()
    for row in rows:
        ref=str(row.get("ref") or "").strip().upper()
        pin=str(row["pin"] if row["pin"] is not None else "").strip()
        if ref not in owners or owners[ref].get("mount")!="SMT" or not pin:
            raise ValueError(f"焊盘位号/引脚无效：{ref}/{pin}")
        side=str(row.get("side") or "").strip().lower()
        if side not in ("top","bottom") or side!=owners[ref].get("side"):
            raise ValueError(f"焊盘装配面不一致：{ref}/{pin}")
        x,y=finite(row["x"]),finite(row["y"])
        if board_bounds and not(board_bounds.left<=x<=board_bounds.right and board_bounds.bottom<=y<=board_bounds.top):
            raise ValueError(f"焊盘超出板图：{ref}/{pin}")
        key=(ref,pin.upper());location=(side,x,y)
        if key in seen or location in locations:
            raise ValueError(f"重复引脚或中心：{ref}/{pin}")
        seen.add(key);locations.add(location)
        found.append({"ref":ref,"pin":pin,"side":side,"xy":[x,y]})
    return found
