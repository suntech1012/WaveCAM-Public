"""Local numeric subchecks for full process clauses; external approved parameters."""
from pathlib import Path
import sys,json,math
from dataclasses import dataclass
from .dfm_company import Result,PENDING,CANDIDATE
KEYS={"edge_trace_pad","edge_copper","wave_width","wave_thickness","wave_smt_height","wave_dip_height","wave_track"}
ICT_KEYS={"ict_weak_mm","ict_power_mm","ict_tiny_mm","ict_pitch_mm","ict_edge_mm","ict_height_low","ict_height_mid","ict_gap_low","ict_gap_mid","ict_gap_high","ict_sensitive_add","ict_bga_add"}
from .dfm_wave_spacing import SPACING_KEYS
from .dfm_dip_ring import RING_KEYS
from .dfm_slot_clearance import SLOT_KEYS
from .dfm_grip import GRIP_KEYS
SILK_MASK_KEYS={"silk_width_pref","silk_width_min","silk_text_pref","silk_text_min","mask_open_min","mask_open_max"}
def default_clause_profile():
 return Path(sys.executable).parent/"pcba-clause-limits.json" if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[2]/"local_rules"/"pcba-clause-limits.json"
def load_clause_profile(path):
 p=Path(path)
 if p.stat().st_size>32000:raise ValueError("条款参数过大")
 data=json.loads(p.read_text(encoding="utf-8-sig"))
 if set(data)!={"schema","source","values"} or data["schema"]!=1 or not isinstance(data["source"],str) or not (KEYS<=set(data["values"]) and set(data["values"])<=KEYS|ICT_KEYS|SILK_MASK_KEYS|SPACING_KEYS|RING_KEYS|SLOT_KEYS|GRIP_KEYS and all(not(set(data["values"])&g) or g<=set(data["values"]) for g in (ICT_KEYS,SILK_MASK_KEYS,SPACING_KEYS,RING_KEYS,SLOT_KEYS,GRIP_KEYS))):raise ValueError("条款参数格式无效")
 if any(type(x) not in (float,int) or not math.isfinite(x) or not 0<x<=1000 for x in data["values"].values()):raise ValueError("条款参数范围无效")
 if data["values"]["edge_copper"]>data["values"]["edge_trace_pad"]:raise ValueError("板边限值关系错误")
 if ICT_KEYS<=data["values"].keys():
  q=data["values"]
  if not(q["ict_tiny_mm"]<=q["ict_weak_mm"]<=q["ict_power_mm"] and q["ict_height_low"]<q["ict_height_mid"] and q["ict_gap_low"]<=q["ict_gap_mid"]<=q["ict_gap_high"]):raise ValueError("ICT限值关系错误")
 return data
def enrich_clause(item,res,board,facts,profile,evidence,snapshot=None):
 """Return original row with independent subcheck evidence, not whole-clause approval."""
 if not profile or res.status in ("条件不适用","本条件不适用") or board.preview_only_reason:return res
 t=profile["values"];source=profile["source"]
 if item["title"].startswith("核对禁布区与实际走线铜皮"):
  from .dfm_nominal import nominal_contours
  from .copper import build_copper,edge_minimum
  contour=snapshot.outline if snapshot is not None else nominal_contours(board)
  if not contour:return res
  layers=[l for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路")]
  if not layers:return res
  measured,note=edge_minimum(contour,[(l.name,build_copper(l)) for l in layers])
  if not measured:return res
  val,layer,point,count,closure=measured
  error=0.006+closure[1]
  lower=t["edge_copper"];upper=t["edge_trace_pad"]
  if val+error<lower:
   verdict="几何子条件存在风险候选（实际特殊例外另核）";status=CANDIDATE
  elif val-error>=upper and not closure[0]:
   verdict="全部铜几何满足更严格距离子条件；原禁布区及安装孔仍需独立核对";status="已实测·待补证据"
  else:
   verdict="铜类别、边界微缝或临界值尚需核对；不能关闭复合条款";status="已实测·待补证据"
  if item.get("id")=="4.3.2":
   from .dfm_pad_edge import pad_edge_evidence
   from .dfm_focus import Snapshot
   try:typed=pad_edge_evidence(snapshot or Snapshot(board),upper)
   except (ValueError,ArithmeticError,TypeError,KeyError):typed=None
   if typed:
    chosen=typed.status if typed.status=="规则判定不符合" or typed.status==CANDIDATE else status
    return Result(chosen,f"{source} / 普通铜皮名义最小 {val:.3f} mm；{typed.note}",typed.xy,typed.measured,f"铜皮≥{lower:g} / 走线焊盘≥{upper:g} mm")
  return Result(status, f"{source} / 禁布区板边子条件：{verdict}。{note}",(point.x,point.y),f"{val:.3f} mm",f"铜箔≥{lower:g} / 走线焊盘≥{upper:g} mm")
 if item["title"].startswith("核对波峰焊幅面和操作空间"):
  proc=(evidence or {}).get("process",{})
  if facts.wave_side not in ("顶层","底层") and proc.get("wave") is not True:return res
  checked=[];missing=[];violations=[]
  def check(name,v,key):
   if type(v) not in (int,float) or not math.isfinite(v) or v<=0:missing.append(name);return
   limit=t[key];checked.append(f"{name} {v:g}/{limit:g} mm")
   if v>limit:violations.append(name)
  # Actual loaded assembly width includes the carrier; board bounds are not a proxy.
  check("实际过炉宽度",proc.get("wave_loaded_width_mm"),"wave_width")
  try:th=float(facts.thickness_mm)
  except (ValueError,TypeError):th=proc.get("finished_thickness_mm")
  check("成品板厚",th,"wave_thickness")
  side=("top" if facts.wave_side=="顶层" else "bottom" if facts.wave_side=="底层" else proc.get("wave_side"))
  components=(evidence or {}).get("components",[])
  covered=(evidence or {}).get("coverage",{}).get("components") is True
  for mount,key,name in (("SMT","wave_smt_height","焊接面SMT最高"),("DIP","wave_dip_height","DIP最高")):
   these=[x for x in components if x.get("mount")==mount and (mount!="SMT" or x.get("side")==side)]
   if not these:
    if not covered or (mount=="SMT" and side not in ("top","bottom")):missing.append(name)
    continue
   vals=[x.get("height") for x in these]
   if len(vals)!=len(these) or not all(type(v) in (int,float) and math.isfinite(v) and v>0 for v in vals):missing.append(name)
   else:check(name,max(vals),key)
  if not checked:return res
  if not covered:missing.append("完整器件清单")
  # Track/grip edges and mechanical layout require confirmed direction/path.
  missing.append("轨道边、治具及空间/工艺例外")
  return Result(CANDIDATE if violations else "已实测·待补证据",f"{source} / 波峰焊尺寸子条件: "+("超限候选 "+ "、".join(violations) if violations else "已测子条件未见超限")+"；待核对："+ "、".join(missing),None,"；".join(checked),"已配置各尺寸上限")
 if item["title"].startswith("核对测试点可达、布局与探针避让") and ICT_KEYS<=t.keys():
  from .dfm_ict_subchecks import ict_subchecks
  from .dfm_focus import Snapshot
  try:out=ict_subchecks(snapshot or Snapshot(board),evidence or {},t)
  except (ValueError,ArithmeticError,TypeError,KeyError):return res
  if not out:return res
  def fmt(x):return "未测" if x is None else f"{x:.3f} mm"
  missing=out["missing"]+["探针/实际接触、网络及测试治具"]
  status=CANDIDATE if out["violations"] else "已实测·待补证据"
  point=out["violations"][0][0] if out["violations"] else None
  return Result(status,f"{source} / ICT：已按原文高度三档比对，而非重点清单二档。异常子条件 {len(out['violations'])}；待核对："+"、".join(missing),point,
    f"接触 {fmt(out['min_contact'])}；中心距 {fmt(out['pitch'])}；板边 {fmt(out['edge'])}；本体 {fmt(out['body_gap'])}",
    "按弱/强电类型、中心距、板边及高度三档限值")
 if item["title"].startswith("核对丝印线宽、字高、可辨识与颜色") and SILK_MASK_KEYS<=t.keys():
  from .dfm_focus import Snapshot
  snap=snapshot or Snapshot(board)
  return silk_width_result(snap,t,source,item.get("id")=="4.4.1a" and item.get("scope")=="有丝印") or res
 if item["title"].startswith("核对常规焊盘开窗及规则例外") and SILK_MASK_KEYS<=t.keys():
  from .dfm_silk_mask import mask_expansion
  from .dfm_focus import Snapshot
  snap=snapshot or Snapshot(board)
  try:vals,unknown=mask_expansion(snap,evidence or {})
  except (ValueError,ArithmeticError,TypeError,KeyError):return res
  if vals:
   d,p,point,confirmed=min(vals,key=lambda x:x[0])
   candidates=sum(m<t["mask_open_min"]-1e-6 for m,h,xy,k in vals)
   res=Result(CANDIDATE if candidates else "已实测·待补证据",f"{source} / 单焊盘单开窗包含关系 {len(vals)} 个；已声明普通焊盘 {sum(k for _,_,_,k in vals)}；小于常规开窗候选 {candidates}；另有 {unknown} 个无法一一对应。",point,f"最小 {d:.3f} mm",f"{t['mask_open_min']:g}–{t['mask_open_max']:g} mm")
  if (item.get("id")=="4.4.4" and item["title"]=="核对常规焊盘开窗及规则例外"
      and item.get("scope")=="明确常规焊盘和图层极性"):
   from .dfm_mask_expansion import result as expansion_result
   return expansion_result(snap,t,evidence or {},source,res)
  return res
 if SPACING_KEYS<=t.keys():
  from .dfm_wave_spacing import wave_spacing,connector_spacing,smt_spacing
  from .dfm_focus import Snapshot
  if item["title"].startswith(("核对同类器件之间的间距","核对不同类器件及 SMT 间距")):
   proc=(evidence or {}).get("process",{})
   side={"顶层":"top","底层":"bottom"}.get(facts.wave_side,proc.get("wave_side") if proc.get("wave") is True else None)
   wave=smt=None
   if side in ("top","bottom"):
    try:wave=wave_spacing(snapshot or Snapshot(board),evidence or {},t,side,item["title"].startswith("核对不同类"))
    except (ValueError,ArithmeticError,TypeError,KeyError):pass
   try:smt=smt_spacing(evidence or {},t,"same" if item["title"].startswith("核对同类") else "mixed")
   except (ValueError,ArithmeticError,TypeError,KeyError):pass
   if wave and smt:
    risk=next((x for x in (wave,smt) if x.status==CANDIDATE),None)
    return Result(CANDIDATE if risk else "已实测·待补证据",wave.note+"；"+smt.note,(risk or wave).xy,wave.measured+"；SMT "+smt.measured,wave.limit+"；"+smt.limit)
   if wave or smt:return wave or smt
  if item["title"].startswith("核对限高、连接器附近布局及易损件保护"):
   result=connector_spacing(evidence or {},t["connector_recommended"])
   if result:return result
 if item["title"].startswith("核对 PTH 与 NPTH 属性及 NPTH 铜盘"):
  from .dfm_drill_report import npth_pad_evidence,npth_confirmed_pad_violation
  from .dfm_focus import Snapshot
  try:
   snap=snapshot or Snapshot(board)
   result=npth_confirmed_pad_violation(snap,board) if item["id"]=="4.16.10f" else None
   if result is None and item["id"]=="4.16.10f":
    from .dfm_npth_source import npth_source_result
    result=npth_source_result(board)
   if result is None:result=npth_pad_evidence(snap,board)
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if item["id"] in ("4.16.10a","4.16.10d","4.16.10e") and item["title"].startswith(("核对 NPTH 定位孔","核对测试点属性及命名","核对 SMD 焊盘属性")):
  from .dfm_cad_checks import locating_holes,testpoint_attributes,smd_attributes
  from .dfm_focus import Snapshot
  try:
   if item["id"]=="4.16.10a":result=locating_holes(board,evidence or {})
   else:result=(testpoint_attributes if item["id"]=="4.16.10d" else smd_attributes)(snapshot or Snapshot(board),evidence or {})
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if item["id"]=="4.16.10b" and item["title"].startswith("检查特定 SOT-89"):
  from .dfm_cad_checks import sot89_middle_pad
  from .dfm_focus import Snapshot
  try:result=sot89_middle_pad(snapshot or Snapshot(board),evidence or {})
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if item["id"]=="4.16.10c" and item["title"].startswith("核对 Mark 对象类型及命名"):
  from .dfm_cad_checks import mark_attributes
  from .dfm_focus import Snapshot
  try:result=mark_attributes(snapshot or Snapshot(board),evidence or {})
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if item["id"] in ("T21.30","T21.31") and item["title"].startswith(("核对导线未与器件引脚共用金属化孔","核对不同引线未共用金属化孔")):
  from .dfm_cad_checks import shared_hole_connections
  try:result=shared_hole_connections(board,evidence or {},wire_only=item["id"]=="T21.30")
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if item["id"]=="T21.07" and item["title"].startswith("核对最小电气间隙"):
  from .dfm_electrical import electrical_clearance
  from .dfm_focus import Snapshot
  try:result=electrical_clearance(snapshot or Snapshot(board),evidence or {})
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if GRIP_KEYS<=t.keys() and item["id"] in ("T21.03","4.3.3b") and item["title"].startswith(("核对夹持边禁放区","核对夹持边和过炉轨道余量")):
  from .dfm_grip import grip_clearance
  from .dfm_focus import Snapshot
  snap=snapshot or Snapshot(board)
  try:
   result=grip_clearance(snap,board,evidence or {},t["grip_component_min"])
   if item["id"]=="T21.03" and result:return result
   if item["id"]=="4.3.3b":
    track=grip_clearance(snap,board,evidence or {},t["track_component_min"],track=True)
    if result and track:
     bad=next((x for x in (result,track) if x.status==CANDIDATE),None)
     status=CANDIDATE if bad else "规则判定符合" if all(x.status=="规则判定符合" for x in (result,track)) else "已实测·待补证据"
     return Result(status,result.note+"；"+track.note,(bad or track).xy,result.measured+"；"+track.measured,result.limit+"；"+track.limit)
    if result or track:
     x=result or track
     return Result(CANDIDATE if x.status==CANDIDATE else "已实测·待补证据",x.note+"；另一子条件尚未确认。",x.xy,x.measured,x.limit)
  except (ValueError,ArithmeticError,TypeError,KeyError):pass
 if SLOT_KEYS<=t.keys() and item["id"]=="4.6.2c" and item["title"].startswith("核对槽孔至 DIP 焊盘"):
  from .dfm_slot_clearance import slot_clearance
  from .dfm_focus import Snapshot
  proc=(evidence or {}).get("process",{})
  side={"顶层":"top","底层":"bottom"}.get(facts.wave_side,proc.get("wave_side") if proc.get("wave") is True else None)
  try:result=slot_clearance(snapshot or Snapshot(board),board,evidence or {},t["wave_slot_pad_gap"],side)
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 if RING_KEYS<=t.keys() and item["title"].startswith("核对孔径与孔环"):
  from .dfm_dip_ring import dip_ring_layout
  from .dfm_focus import Snapshot
  try:result=dip_ring_layout(snapshot or Snapshot(board),board,evidence or {},t)
  except (ValueError,ArithmeticError,TypeError,KeyError):result=None
  if result:return result
 return res


def silk_width_result(snap,t,source,allow_witness):
 from .dfm_silk_mask import silk_strokes,confirmed_thin_silk
 if allow_witness:
  proof=confirmed_thin_silk(snap,t["silk_width_min"],source)
  if proof is not None:return proof
 vals,unknown=silk_strokes(snap)
 if not vals:return None
 val,point=min(vals);bad=sum(x+1e-7<t["silk_width_min"] for x,_ in vals)
 return Result(CANDIDATE if bad else "已实测·待补证据",f"{source} / 丝印笔画名义实测 {len(vals)} 条；低于最小要求 {bad} 条；未能按圆笔画量测 {unknown} 个。字形、最小字符高度及颜色仍需独立确认。",point,f"{val:.3f} mm",f"宜≥{t['silk_width_pref']:g}；最低≥{t['silk_width_min']:g} mm")
