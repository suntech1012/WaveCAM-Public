"""Silk stroke and mask expansion evidence from explicit geometry."""
from collections import Counter
from shapely import Point,STRtree,hausdorff_distance
from .model import Draw,Flash,Region
from .dfm_focus import SIDES
from shapely.errors import GEOSException
def silk_strokes(snapshot):
 """Nominal circular pen widths only: not vector fonts' character heights."""
 vals=[];unknown=0
 for side in SIDES:
  data=snapshot.face(side,"丝印")
  if not data.layer:continue
  if not data.complete:unknown+=1
  for g,o in data.shapes:
   if isinstance(o,Draw) and o.aperture.is_round and not o.aperture.macro_geometry and not o.aperture.hole:
    vals.append((o.aperture.size_x,(o.start.x,o.start.y)))
   elif isinstance(o,(Region,Flash,Draw)):unknown+=1
 return vals,unknown

def mask_expansion(snapshot,evidence):
 """Nearest clear margin from surviving pad to single opening; not all mask rules."""
 results=[];unknown=0
 process=evidence.get("process",{})
 normals=evidence.get("smd_pads",[])
 for side in SIDES:
  cu=snapshot.face(side,"线路");ma=snapshot.face(side,"阻焊")
  if not cu.shapes or not ma.shapes:continue
  is_open=bool(ma.layer and (ma.layer.file_polarity=="negative" or not ma.layer.file_polarity and process.get("mask_openings") is True))
  openings=[g for g,o in ma.shapes];tree=STRtree(openings)
  flashes=[(g,o) for g,o in cu.shapes if isinstance(o,Flash)]
  pads_tree=STRtree([g for g,o in flashes]) if flashes else None
  for g,o in flashes:
   ids=tree.query(g,predicate="covered_by")
   if len(ids)!=1:unknown+=1;continue
   m=openings[int(ids[0])]
   if pads_tree is not None and len(pads_tree.query(m,predicate="intersects"))!=1:unknown+=1;continue
   p=(o.center.x,o.center.y)
   known=any(x.get("side")==side and x.get("ordinary") is True and tuple(x.get("xy",()))==p for x in normals)
   lower=g.distance(m.boundary);upper=float(hausdorff_distance(g.boundary,m.boundary,densify=.25))
   results.append((lower,upper,p,known and cu.complete and ma.complete and is_open))
 return results,unknown


def confirmed_thin_silk(snapshot,minimum,source="已配置规则"):
 """Positive nominal violation witness on an isolated straight circular stroke.

 Probe a short interior rectangle around the source centerline. Only the same
 surviving ink geometry may intersect it; an adjacent stroke or fill defeats
 the proof. Check three cross sections with conservative geometry error.
 This does not infer text height, colour, physical ink or legibility.
 """
 import math
 from shapely import Polygon,LineString
 from .dfm_legend_pad import _trust
 from .dfm_company import Result
 if not isinstance(minimum,(int,float)) or not math.isfinite(minimum) or minimum<=0:return None
 witnesses=[];checked=set()
 for side in SIDES:
  ink=snapshot.face(side,"丝印")
  if not _trust(ink,side,"legend","positive"):continue
  margin=max(.0001,2*ink.approximation_mm+1e-7)
  geoms=[g for g,_ in ink.shapes];tree=STRtree(geoms)
  for i,(g,o) in enumerate(ink.shapes):
   if not isinstance(o,Draw) or o.arc or not o.aperture.is_round or o.aperture.macro_geometry or o.aperture.hole:continue
   width=o.aperture.size_x
   if not math.isfinite(width) or not 0<width+2*margin<minimum:continue
   ax,ay=o.start.x,o.start.y;bx,by=o.end.x,o.end.y
   length=math.hypot(bx-ax,by-ay)
   if length<max(.15,2*minimum):continue
   key=(side,min((ax,ay),(bx,by)),max((ax,ay),(bx,by)),width)
   if key in checked:continue
   checked.add(key)
   ux,uy=(bx-ax)/length,(by-ay)/length;vx,vy=-uy,ux
   for frac in (.25,.5,.75):
    if min(frac,1-frac)*length<.75*minimum:continue
    x,y=ax+frac*(bx-ax),ay+frac*(by-ay)
    r=minimum/2+margin;h=min(.025,minimum/4)
    q=Polygon([(x+a*h*ux+b*r*vx,y+a*h*uy+b*r*vy)
              for a,b in ((-1,-1),(1,-1),(1,1),(-1,1))])
    try:
     hits=tree.query(q,predicate="intersects")
     if not all(int(j)==i or geoms[int(j)].equals(g) for j in hits):continue
     vals=[]
     for delta in (-h/2,0.,h/2):
      px,py=x+delta*ux,y+delta*uy
      if not g.covers(Point(px,py)):break
      chord=LineString([(px-r*vx,py-r*vy),(px+r*vx,py+r*vy)])
      m=g.intersection(chord).length
      # Source and surviving cross section agree within numerical error.
      # This avoids measuring a tiny unrelated clear-cut sliver or endpoint.
      if not math.isfinite(m) or abs(m-width)>2*margin or m+2*margin>=minimum:break
      vals.append(m)
     if len(vals)==3:
      witnesses.append((max(vals),(x,y),side,margin,width));break
    except (ValueError,GEOSException,ArithmeticError):continue
 if not witnesses:return None
 w=min(witnesses,key=lambda x:x[0]);value,where,side,margin,width=w
 note=(f"{source} / {len(witnesses)} 条明确同面、严格正片丝印源直线具有孤立窄笔画。"
       f"最小可证处 {side} 源笔宽 {width:.5f} mm，局部三截面最大 {value:.5f} mm，"
       f"计入 {2*margin:.5f} mm 保守几何误差仍低于最低 {minimum:g} mm；"
       "排除了邻近笔画填厚。建议加粗或重排丝印；仅判名义设计线宽不符合，不认定实际印刷、字符高度或颜色。")
 return Result("规则判定不符合",note,where,f"{value:.3f} mm；{len(witnesses)} 条",f"最低≥{minimum:g} mm")
