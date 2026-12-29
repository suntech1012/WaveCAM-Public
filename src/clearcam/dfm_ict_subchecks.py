"""Local ICT nominal shape, point pitch, and component clearance subchecks."""
from collections import defaultdict
from math import isfinite
from shapely import Point,STRtree,box
from shapely.affinity import rotate,translate
from .dfm_focus import _poly,xy,positive

def ict_subchecks(snapshot,evidence,t):
 points=evidence.get("test_points",[]);bodies=evidence.get("components",[])
 if not points:return None
 coverage=evidence.get("coverage",{})
 values=[];risk=[];missing=[]
 if coverage.get("test_points") is not True:missing.append("完整测试点属性与清单")
 if coverage.get("components") is not True:missing.append("完整器件本体/类别/高度")
 if not snapshot.outline or snapshot.outline[2][0]:missing.append("可信生产板框（名义微缝不足以验收）")
 byside=defaultdict(list)
 for i,v in enumerate(points):
  p=xy(v["xy"]);side=v.get("side")
  if side not in ("top","bottom"):missing.append("测试点装配面");continue
  label=v.get("ref") or f"TP候选{i+1}"
  shape=v.get("shape","circle")
  if shape=="circle":
   size=positive(v["diameter"]);g=Point(*p).buffer(size/2,quad_segs=64)
  elif shape=="square":
   size=positive(v["size_mm"]);g=translate(rotate(box(-size/2,-size/2,size/2,size/2),float(v.get("rotation",0)),origin=(0,0)),*p)
  else:missing.append("测试点实际形状/尺寸");continue
  role=v.get("role")
  if role=="weak":
   if shape!="circle" or size<t["ict_weak_mm"]:risk.append((p,"弱电测试点尺寸/形状"))
  elif role in ("power","high_current"):
   if shape!="square" or size<t["ict_power_mm"]:risk.append((p,"电源/强电测试点尺寸/形状"))
  else:
   missing.append("弱电/强电/电源分类")
   if size<t["ict_tiny_mm"]:risk.append((p,"测试点低于极小尺寸候选"))
  values.append(size);byside[side].append((v,p,g,label))
 pitch=None;edge=None;body_gap=None;comp_count=0;visits=0
 upper=t["ict_gap_high"]+max(t["ict_sensitive_add"],t["ict_bga_add"])
 for side,items in byside.items():
  centers=[Point(*p) for _,p,_,_ in items];tree=STRtree(centers)
  for i,(_,p,g,label) in enumerate(items):
   distance=snapshot.nearest_edge(g)
   if distance is not None:
    edge=distance if edge is None else min(edge,distance)
    if distance<t["ict_edge_mm"]:risk.append((p,"测试点到板边距离"))
   if len(centers)>1:
    ids=tree.query(centers[i],predicate="dwithin",distance=t["ict_pitch_mm"])
    for j in ids:
     j=int(j)
     if i>=j:continue
     v=centers[i].distance(centers[j]);pitch=v if pitch is None else min(pitch,v)
     if v<t["ict_pitch_mm"]:risk.append((p,"测试点中心间距"))
    identities=[j for j in ids if int(j)!=i]
    if not identities:
     _,dist=tree.query_nearest(centers[i],exclusive=True,all_matches=False,return_distance=True)
     if len(dist):pitch=float(dist[0]) if pitch is None else min(pitch,float(dist[0]))
   # Build body indexes once per face below.
  comps=[]
  for v in bodies:
   if v.get("side")!=side:continue
   if not v.get("family") or "height" not in v:missing.append("器件高度及应力类别");continue
   h=positive(v["height"]);family=str(v["family"]).lower()
   lim=t["ict_gap_low"] if h<=t["ict_height_low"] else t["ict_gap_mid"] if h<=t["ict_height_mid"] else t["ict_gap_high"]
   if family in ("mlcc","glass_diode","crystal"):lim+=t["ict_sensitive_add"]
   if family=="bga":lim+=t["ict_bga_add"]
   comps.append((_poly(v),lim))
  if comps:
   body_tree=STRtree([g for g,_ in comps])
   for _,p,g,label in items:
    nearest=int(body_tree.nearest(g));d=g.distance(comps[nearest][0]);body_gap=d if body_gap is None else min(body_gap,d)
    for j in body_tree.query(g,predicate="dwithin",distance=upper):
     visits+=1
     if visits>300000:raise ValueError("测试点器件匹配候选超限")
     body,lim=comps[int(j)];d=g.distance(body);comp_count+=1
     if d<=lim:risk.append((p,"测试点到器件净距"))
 if not values:return None
 return dict(count=len(values),min_contact=min(values),pitch=pitch,edge=edge,body_gap=body_gap,
   violations=list(dict.fromkeys(risk)),missing=list(dict.fromkeys(missing)),comp_count=comp_count)
