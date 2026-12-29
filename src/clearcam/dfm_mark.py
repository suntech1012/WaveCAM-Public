"""Nominal fiducial measurements. Geometric lookalikes are never Mark identity."""
from dataclasses import dataclass
import math
from shapely import Point,STRtree
from shapely.ops import unary_union
from .model import Flash

@dataclass(frozen=True)
class MarkMeasurement:
 side:str
 xy:tuple
 diameter:float|None
 opening:float|None
 edge:float|None
 source:str
 scope:str=""
 cad_name:str=""
 complete:bool=False

def declared_marks(board,snapshot,evidence):
 declared=evidence.get("fiducials",[])
 process=evidence.get("process",{})
 def location(x):
  p=x.get("xy")
  if not isinstance(p,(list,tuple)) or len(p)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in p):raise ValueError("光学点坐标无效")
  return tuple(map(float,p))
 result=[]
 for side in ("top","bottom"):
  cu=snapshot.face(side,"线路");mask=snapshot.face(side,"阻焊")
  attrs=[]
  for geom,obj in cu.shapes:
   if isinstance(obj,Flash) and str(obj.aperture.pad_function).replace("_","").lower()=="fiducialpad":
    attrs.append(((obj.center.x,obj.center.y),{},"Gerber X2 明确属性"))
  known=[(location(x),x,"明确的设计资料") for x in declared if x.get("side")==side]
  # An explicitly linked declaration overrides X2 identity at exactly the same place.
  for p,x,source in attrs:
   if not any(math.dist(p,q)<=.00001 for q,_,_ in known):known.append((p,x,source))
  coords=[p for p,_,_ in known]
  if len(set(coords))!=len(coords):raise ValueError("光学点声明重复")
  cu_flashes=[(g,obj) for g,obj in cu.shapes if isinstance(obj,Flash)]
  ct=STRtree([g for g,_ in cu_flashes]) if cu_flashes else None
  windows=[g for g,_ in mask.shapes];mt=STRtree(windows) if windows else None
  mask_ok=bool(mask.layer and (mask.layer.file_polarity=="negative" or process.get("mask_openings") is True and mask.layer.file_polarity==""))
  for p,x,source in known:
   center=Point(*p);diameter=None;opening=None
   if ct is not None:
    ids=ct.query(center,predicate="covered_by")
    f=[(g,o) for j in ids for g,o in [cu_flashes[int(j)]] if math.hypot(o.center.x-p[0],o.center.y-p[1])<=.00001 and o.aperture.is_round and not o.aperture.hole and not o.aperture.macro_geometry]
    if len(f)==1:
     g,o=f[0];nom=o.aperture.size_x
     # Confirm surviving solid circle with no material removed by clears.
     target=center.buffer(nom/2,quad_segs=48)
     if g.covers(center) and abs(target.area-g.area)<=max(1e-6,nom*.001):diameter=nom
   if mt is not None:
    i=mt.query(center,predicate="covered_by")
    if len(i):
     # Include all touching openings, not just the aperture width.
     region=unary_union([windows[int(j)] for j in i])
     opening=2*center.distance(region.boundary)
   edge=snapshot.nearest_edge(center)
   complete=bool(cu.complete and mask.complete and mask_ok and diameter is not None and opening is not None and edge is not None and snapshot.outline and snapshot.outline[2][0]==0)
   result.append(MarkMeasurement(side,p,diameter,opening,edge,source,str(x.get("scope","")),str(x.get("cad_name","")),complete))
 return result
