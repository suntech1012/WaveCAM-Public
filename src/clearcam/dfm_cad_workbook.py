"""Import explicit, version-scoped CAD evidence via a bounded local workbook."""
from pathlib import Path
from zipfile import ZipFile,BadZipFile
from collections import defaultdict
from copy import deepcopy
import math,re
from .dfm_project import finite
from .dfm_bom import REF

SCHEMA={
 "Mark":("fiducials",("Side","X mm","Y mm","Scope","CAD Name","CAD Footprint")),
 "TestPoint":("cad_test_points",("Side","X mm","Y mm","CAD Name","Test Point","CAD Footprint")),
 "LocatingHole":("cad_locating_holes",("RefDes","X mm","Y mm","Diameter mm","NPTH","CAD Layer")),
 "SMDPad":("cad_smd_pads",("RefDes","Pin","Side","X mm","Y mm","SMD","TH","Via")),
 "SOT89Pad":("cad_sot89_pads",("RefDes","Footprint","Pin","Side","X mm","Y mm","CAD Pad Object ID")),
 "HoleConnection":("cad_hole_connections",("Kind","RefDes","Lead ID","X mm","Y mm","Diameter mm")),
 "PhysicalLead":("physical_leads",("RefDes","Lead ID")),
 "WireEnd":("wire_ends",("Lead ID",)),
}
MAX_ROWS=20000

def _text(v,label,*,optional=False):
 if v is None and optional:return ""
 if not isinstance(v,str) or not v.strip() or len(v.strip())>120 or not v.strip().isprintable():raise ValueError(f"{label} 缺少或格式无效")
 return v.strip()
def _ref(v,*,optional=False):
 s=_text(v,"位号",optional=optional).upper()
 if s and not REF.fullmatch(s):raise ValueError("位号格式无效")
 return s
def _enum(v,allowed):
 s=_text(v,"分类").casefold()
 if s not in allowed:raise ValueError("分类无效")
 return s
def _bool(v):
 if type(v) is bool:return v
 s=str(v if v is not None else "").strip().casefold()
 if s in ("yes","true","1","是"):return True
 if s in ("no","false","0","否"):return False
 raise ValueError("布尔字段必须明确 yes/no")
def _num(v,positive=False):
 return finite(v,positive)
def _location(x,y,bounds):
 pos=[_num(x),_num(y)]
 if bounds is not None and not(bounds.left<=pos[0]<=bounds.right and bounds.bottom<=pos[1]<=bounds.top):raise ValueError("坐标超出当前板范围")
 return pos

def _parse_row(sheet,a,bounds):
 if sheet=="Mark":
  side,x,y,scope,name,footprint=a; rec=dict(side=_enum(side,("top","bottom")),xy=_location(x,y,bounds),scope=_enum(scope,("global","local")),cad_name=_text(name,"CAD名称"),cad_footprint=_bool(footprint))
  return rec,(rec["side"],*rec["xy"])
 if sheet=="TestPoint":
  side,x,y,name,test,footprint=a; rec=dict(side=_enum(side,("top","bottom")),xy=_location(x,y,bounds),cad_name=_text(name,"CAD名称"),test_point=_bool(test),cad_footprint=_bool(footprint))
  return rec,(rec["side"],*rec["xy"])
 if sheet=="LocatingHole":
  ref,x,y,d,npth,layer=a;rec=dict(ref=_ref(ref),xy=_location(x,y,bounds),diameter_mm=_num(d,True),npth=_bool(npth),cad_layer=_enum(layer,("drill","keepout","mechanical")))
  return rec,tuple(rec["xy"])
 if sheet=="SMDPad":
  ref,pin,side,x,y,smd,th,via=a;rec=dict(ref=_ref(ref),pin=_text(str(pin) if type(pin) is int else pin,"引脚"),side=_enum(side,("top","bottom")),xy=_location(x,y,bounds),smd=_bool(smd),th=_bool(th),via=_bool(via))
  return rec,(rec["ref"],rec["pin"],rec["side"],*rec["xy"])
 if sheet=="SOT89Pad":
  ref,foot,pin,side,x,y,obj=a;rec=dict(ref=_ref(ref),footprint=_text(foot,"封装"),pin=_text(str(pin) if type(pin) is int else pin,"引脚"),side=_enum(side,("top","bottom")),xy=_location(x,y,bounds),object_id=_text(obj,"CAD焊盘对象ID"))
  return rec,(rec["ref"],rec["pin"],rec["object_id"],*rec["xy"])
 if sheet=="HoleConnection":
  kind,ref,lead,x,y,d=a;kind=_enum(kind,("wire","lead"));ref=_ref(ref,optional=kind=="wire")
  if kind=="wire" and ref:raise ValueError("导线端不填写器件位号")
  rec=dict(kind=kind,ref=ref,lead_id=_text(lead,"物理引线ID"),xy=_location(x,y,bounds),diameter_mm=_num(d,True))
  # Different physical leads may deliberately share a hole to reveal a risk.
  return rec,(kind,ref,rec["lead_id"])
 if sheet=="PhysicalLead":
  ref,lead=a;rec=dict(ref=_ref(ref),lead_id=_text(lead,"物理引线ID"));return rec,(rec["ref"],rec["lead_id"])
 if sheet=="WireEnd":
  rec=dict(lead_id=_text(a[0],"导线端ID"));return rec,rec["lead_id"]
 raise ValueError("未知表")

def _read(ws,headers):
 if ws.sheet_state!="visible":raise ValueError("不读取隐藏的资料页")
 ws.reset_dimensions()
 out=[];header_seen=False
 for i,row in enumerate(ws.iter_rows()):
  if i>MAX_ROWS:raise ValueError("资料行数超限")
  if len(row)>32:raise ValueError("资料列数超限")
  if any(getattr(c,"data_type","") in ("f","e") for c in row):raise ValueError("资料不得含公式或错误值")
  vals=[c.value for c in row]
  while vals and vals[-1] is None:vals.pop()
  if i==0:
   if tuple(vals)!=headers:raise ValueError(f"{ws.title} 表头不匹配，请使用模板")
   header_seen=True;continue
  if not vals or not any(v is not None and str(v).strip() for v in vals):continue
  if len(vals)>len(headers):raise ValueError("超出模板字段")
  out.append(vals+[None]*(len(headers)-len(vals)))
 if not header_seen:raise ValueError(f"{ws.title} 缺少模板表头")
 return out

def _load_cad_workbook(path,*,board_bounds=None):
 from openpyxl import load_workbook
 p=Path(path)
 if p.suffix.lower()!=".xlsx" or not 0<p.stat().st_size<=8*1024*1024:raise ValueError("请选择8MB以内的XLSX")
 with ZipFile(p) as z:
  infos=z.infolist()
  if len(infos)>256 or sum(x.file_size for x in infos)>32*1024*1024:raise ValueError("工作簿展开过大")
  if len({x.filename.casefold() for x in infos})!=len(infos):raise ValueError("工作簿含重复部件")
  for x in infos:
   if "externallinks/" in x.filename.casefold() or "vbaproject" in x.filename.casefold():raise ValueError("不接受外部链接或宏")
   if x.filename.lower().endswith((".xml",".rels")) and re.search(rb"<!\s*(DOCTYPE|ENTITY)",z.read(x).replace(b"\0",b""),re.I):raise ValueError("不支持XML外部实体")
 wb=load_workbook(p,read_only=True,data_only=False,keep_links=False)
 try:
  if not {"Info","Coverage"}<=set(wb.sheetnames) or set(wb.sheetnames)-{"Info","Coverage","Instructions",*SCHEMA}:raise ValueError("工作表必须使用CAD资料模板")
  info={}
  for k,v in _read(wb["Info"],("Field","Value")):
   if k in info or k not in ("Schema","Board Revision","Coordinates"):raise ValueError("信息字段重复或未知")
   info[k]=v
  if type(info.get("Schema")) is not int or info["Schema"]!=1 or info.get("Coordinates")!="board-top-mm":raise ValueError("资料版本/坐标约定不匹配")
  revision=_text(info.get("Board Revision"),"板版本")
  coverage={}
  for name,value in _read(wb["Coverage"],("Sheet","Complete")):
   if name not in SCHEMA or name in coverage or name not in wb.sheetnames:raise ValueError("完整性声明重复/未知或没有对应工作表")
   coverage[name]=_bool(value)
  data={};flags={}
  for sheet,(key,headers) in SCHEMA.items():
   if sheet not in wb.sheetnames:continue
   seen=set();items=[]
   for a in _read(wb[sheet],headers):
    row,identity=_parse_row(sheet,a,board_bounds)
    if identity in seen:raise ValueError(f"{sheet} 重复记录")
    seen.add(identity);items.append(row)
   data[key]=items
   flags[key]=coverage.get(sheet) is True
  return {"revision":revision,"records":data,"coverage":flags}
 finally:wb.close()

def load_cad_workbook(path,*,board_bounds=None):
 from openpyxl.utils.exceptions import InvalidFileException
 from xml.etree.ElementTree import ParseError
 try:return _load_cad_workbook(path,board_bounds=board_bounds)
 except (BadZipFile,InvalidFileException,ParseError,OverflowError,IndexError) as exc:
  raise ValueError("无法读取CAD工作簿或格式无效") from exc

def merge_cad_workbook(current,parsed,*,confirmed=False):
 if not confirmed:raise ValueError("未确认当前板版本/原点及覆盖声明")
 e=deepcopy(current);cov=e.setdefault("coverage",{});process=e.setdefault("process",{})
 # An imported CAD workbook is a replacement of CAD-specific evidence, not a
 # merge of old versions. Existing BOM/PLM and route evidence remain intact.
 for key,_ in SCHEMA.values():
  e.pop(key,None);cov.pop(key,None)
 e.pop("smd_pads",None);cov.pop("smd_pads",None)
 process.pop("wire_end_ids",None)
 for c in e.get("components",[]):c.pop("physical_lead_ids",None)
 records=parsed["records"];flags=parsed["coverage"]
 for key,items in records.items():
  if key in ("physical_leads","wire_ends"):continue
  e[key]=items;cov[key]=flags.get(key) is True
 # Preserve complete physical lead inventory only for already verified DIP refs.
 leads=defaultdict(list)
 for item in records.get("physical_leads",[]):leads[item["ref"]].append(item["lead_id"])
 components=e.get("components",[]);refs={str(c.get("ref","")).upper():c for c in components if c.get("mount")=="DIP"}
 if flags.get("physical_leads") is True and set(leads)==set(refs) and len(refs)==sum(c.get("mount")=="DIP" for c in components):
  for ref,ids in leads.items():refs[ref]["physical_lead_ids"]=ids
 else:cov["cad_hole_connections"]=False
 if flags.get("wire_ends") is True:
  process["wire_end_ids"]=[i["lead_id"] for i in records.get("wire_ends",[])]
 else:cov["cad_hole_connections"]=False
 e["cad_workbook_revision"]=parsed["revision"]
 return e

def create_template(path):
 from openpyxl import Workbook
 from openpyxl.styles import Font,PatternFill
 wb=Workbook();info=wb.active;info.title="Info"
 info.append(["Field","Value"]);info.append(["Schema",1]);info.append(["Board Revision",""]);info.append(["Coordinates","board-top-mm"])
 cv=wb.create_sheet("Coverage");cv.append(["Sheet","Complete"])
 for sheet,(_,headers) in SCHEMA.items():
  ws=wb.create_sheet(sheet);ws.append(headers);cv.append([sheet,"no"])
  for i,h in enumerate(headers,1):ws.column_dimensions[__import__("openpyxl").utils.get_column_letter(i)].width=max(14,len(h)+3)
 note=wb.create_sheet("Instructions");note.append(["填写说明"])
 for msg in ("填写实际当前板版本；仅使用同版、同原点、板顶视图毫米数据。","Coverage仅在完整核对对应CAD导出范围后改为yes；空表明确完整才可证明无。","布尔字段yes/no，禁止公式；旧文件导入后CAD类证据会被替换。","PhysicalLead与WireEnd为实际物理引线/导线入孔端，不是电气网络。"):
  note.append([msg])
 note.column_dimensions["A"].width=110
 for ws in wb:
  ws.freeze_panes="A2"
  for c in ws[1]:c.font=Font(bold=True,color="FFFFFF");c.fill=PatternFill("solid",fgColor="17365D")
 info.column_dimensions["A"].width=24;info.column_dimensions["B"].width=48;cv.column_dimensions["A"].width=28;cv.column_dimensions["B"].width=18
 wb.save(path)
