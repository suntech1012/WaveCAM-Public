"""SMT nominal stencil geometry: no inferred approved limits or acceptance."""
from dataclasses import dataclass
import math
from shapely import STRtree
from shapely.ops import unary_union
from shapely.errors import GEOSException
from .dfm_focus import Snapshot, SIDES

@dataclass(frozen=True)
class StencilFinding:
 side:str
 count:int
 min_area_mm2:float|None
 min_area_ratio:float|None
 uncovered_count:int
 min_coverage:float|None
 complete:bool
 note:str

def inspect_stencil(board,thickness_mm=None):
 if thickness_mm is not None and (type(thickness_mm) not in (int,float) or not math.isfinite(thickness_mm) or thickness_mm<=0):
  raise ValueError("钢网厚度必须为明确的正数毫米值")
 snap=Snapshot(board);result=[]
 for side in SIDES:
  paste=snap.face(side,"钢网");copper=snap.face(side,"线路")
  if paste.layer is None:continue
  try:
   surface=unary_union([g for g,_ in paste.shapes])
   opened=([surface] if surface.geom_type=="Polygon" else list(getattr(surface,"geoms",()))) if not surface.is_empty else []
   if any(g.geom_type!="Polygon" for g in opened):raise ValueError("钢网开口非平面轮廓")
   cu=[g for g,_ in copper.shapes]
   complete=bool(opened and cu and paste.complete and copper.complete and not board.preview_only_reason)
   if not opened:
    result.append(StencilFinding(side,0,None,None,0,None,False,"钢网图未形成可测开口"));continue
   tree=STRtree(cu) if cu else None;cover=[];areas=[];ratios=[]
   for g in opened:
    if g.area<=0 or g.length<=0:raise ValueError("开口面积/周长无效")
    areas.append(g.area)
    if thickness_mm is not None:ratios.append(g.area/(g.length*thickness_mm))
    if tree is not None:
     ids=tree.query(g,predicate="intersects")
     area=g.intersection(unary_union([cu[int(i)] for i in ids])).area if len(ids) else 0
     cover.append(max(0,min(1,area/g.area)))
   result.append(StencilFinding(side,len(opened),min(areas),min(ratios,default=None),
     sum(v<1e-9 for v in cover),min(cover,default=None),complete,
     "锡膏开口几何面积、开口与铜面重叠比例及面积比为名义测量；需确认钢网厚度、具体工艺限值与焊盘身份。"))
  except (ValueError,ArithmeticError,GEOSException):
   result.append(StencilFinding(side,0,None,None,0,None,False,"图层几何未完整解析"))
 return result

def stencil_rows(board,thickness_mm=None):
 """Extra report evidence only; no unapproved pass thresholds."""
 out=[]
 for f in inspect_stencil(board,thickness_mm):
  area="—" if f.min_area_mm2 is None else f"{f.min_area_mm2:.4f} mm²"
  ratio="未配置厚度" if f.min_area_ratio is None else f"{f.min_area_ratio:.4f}"
  cover="—" if f.min_coverage is None else f"{f.min_coverage*100:.1f}%"
  status="风险候选" if f.uncovered_count else "已实测·待补证据" if f.count else "待补证据"
  note=f"开口 {f.count}；最小面积 {area}；最小面积比 {ratio}；最小铜覆盖 {cover}；零重叠 {f.uncovered_count}。{f.note}"
  if not f.complete:note+=" 图层覆盖不完整。"
  out.append((status,"SMT 钢网开口核对",None,None,SIDES[f.side],None,None,"批准的钢网规格及工艺限值",note,"PCBA 本地","","工艺预检"))
 return out
