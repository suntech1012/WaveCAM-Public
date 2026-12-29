"""Nominal silk ink overlap with explicitly attributed exposed component pad.
A robust same-face positive witness is enough for a design violation.
Absence of a tagged-pad overlap does not prove all pad scope complete.
"""
from collections import Counter
from math import isfinite
from pathlib import Path
import re
from shapely import STRtree,union_all
from shapely.errors import GEOSException
from .model import Flash
from .dfm_company import Result

_ORDINARY={"SMDPAD","BGAPAD","COMPONENTPAD","CONNECTORPAD","CASTELLATEDPAD"}
_ROLES=_ORDINARY|{"VIAPAD","FIDUCIALPAD","TESTPAD","WASHERPAD","HEATSINKPAD"}

def _role(obj):
    return str(obj.aperture.pad_function).replace("_","").upper()

_LEGACY={
    ("top","copper"):(".gtl","toplayer"),("bottom","copper"):(".gbl","bottomlayer"),
    ("top","soldermask"):(".gts","topsolder"),("bottom","soldermask"):(".gbs","bottomsolder"),
    ("top","legend"):(".gto","topoverlay"),("bottom","legend"):(".gbo","bottomoverlay"),
    ("top","paste"):(".gtp","toppaste"),("bottom","paste"):(".gbp","bottompaste"),
}

def _legacy_role(layer,side,role):
    if not layer.source:return False
    suffix,name=_LEGACY[(side,role)]
    src=Path(layer.source)
    if src.suffix.casefold()!=suffix:return False
    try:
        if not src.is_file() or src.is_symlink() or getattr(src,"is_junction",lambda:False)():return False
        choices=[p for p in src.parent.iterdir() if p.stem.casefold()==src.stem.casefold() and p.suffix.casefold()==".extrep"]
        if len(choices)!=1:return False
        rep=choices[0]
        if not rep.is_file() or rep.is_symlink() or getattr(rep,"is_junction",lambda:False)() or not 0<rep.stat().st_size<=256<<10:return False
        roles=re.findall(r"(?im)^[ \t]*"+re.escape(suffix)+r"[ \t]+([^\r\n]+)",rep.read_text(encoding="utf-8-sig",errors="replace"))
        return len(roles)==1 and roles[0].strip().casefold()==name
    except (OSError,ValueError):return False

def _trust(g,side,role,pol):
    l=g.layer
    if not l or not g.complete or l.file_polarity!=pol:return False
    f=l.file_function
    names=("top",) if side=="top" else ("bot","bottom")
    if f:return bool(f[0]==role and f[-1] in names)
    # Old Altium has no X2 FileFunction; a verified explicit same-export
    # report role plus independently declared polarity is not a filename guess.
    return _legacy_role(l,side,role)

def inspect_legend_pads(snap):
    result=[];face_info={};counts=Counter();maximum=None;minimum=None;visits=0
    for side in ("top","bottom"):
        cu,mask,ink=[snap.face(side,k) for k in ("线路","阻焊","丝印")]
        trusted=(_trust(cu,side,"copper","positive") and _trust(mask,side,"soldermask","negative")
                 and _trust(ink,side,"legend","positive"))
        face_info[side]=dict(trusted=trusted,pads=0,exposed=0,untagged=0)
        if not all(g.shapes for g in (cu,mask,ink)):continue
        margin=max(.0001,2*(cu.approximation_mm+mask.approximation_mm+ink.approximation_mm)+1e-7)
        windows=[g for g,_ in mask.shapes];inks=[g for g,_ in ink.shapes]
        wt=STRtree(windows);it=STRtree(inks)
        master_ids=set()
        master=snap.board.reported_pad_masters.get(side)
        if master is not None and cu.complete:
            from .dfm_pad_master import match_master
            matched=match_master(master,cu.shapes)
            if matched.complete:master_ids={i for i,_,_ in matched.matched}
        for index,(g,o) in enumerate(cu.shapes):
            if not isinstance(o,Flash):continue
            role=_role(o)
            # Explicit same-export report-declared CAD Pad Master is also
            # positive pad identity for older Gerber lacking X2. Do not
            # turn an explicitly declared via/noncomponent role into one.
            identity="Gerber X2"
            if not role and index in master_ids:
                role="PAD_MASTER";identity="同包CAD Pad Master"
            if role not in _ROLES|{"PAD_MASTER"}:
                face_info[side]["untagged"]+=1;continue
            face_info[side]["pads"]+=1
            try:
                ids=wt.query(g,predicate="intersects")
                if not len(ids):counts["masked_or_no_opening"]+=1;continue
                exposed=g.intersection(union_all([windows[int(i)] for i in ids]))
                if exposed.is_empty or exposed.area<=0:
                    counts["masked_or_no_opening"]+=1;continue
                ii=it.query(exposed,predicate="intersects")
                face_info[side]["exposed"]+=1
                visits+=len(ids)+len(ii)
                if visits>500000:raise ValueError("silk/pad query budget")
                h=inks[int(it.nearest(exposed))]
                d=exposed.distance(h)
                if not isfinite(d):raise ValueError("invalid distance")
                area=robust=0.
                if len(ii):
                    silk=union_all([inks[int(i)] for i in ii])
                    overlap=exposed.intersection(silk)
                    area=overlap.area
                    if area>0 and trusted:
                        inner=exposed.buffer(-margin).intersection(silk.buffer(-margin))
                        robust=inner.area
                row=dict(side=side,ref=o.component_ref,pin=o.pin_number,role=role,identity=identity,xy=[o.center.x,o.center.y],
                         exposed_area_mm2=exposed.area,edge_gap_mm=d,overlap_area_mm2=area,
                         robust_overlap_mm2=robust,margin_mm=margin,trusted=trusted)
                if trusted and role in _ORDINARY|{"PAD_MASTER"} and robust>1e-7:
                    state="robust_component_pad_overlap"
                    if maximum is None or robust>maximum["robust_overlap_mm2"]:maximum=row
                elif area>0:state="overlap_candidate"
                elif d<=margin:state="near_contact"
                else:state="separated"
                row["state"]=state;counts[state]+=1;result.append(row)
                if minimum is None or d<minimum["edge_gap_mm"]:minimum=row
            except (ValueError,GEOSException,ArithmeticError):
                face_info[side]["trusted"]=False;counts["unverified"]+=1
    return dict(records=result,counts=dict(counts),faces=face_info,best_violation=maximum,minimum=minimum)

def direct_legend_pad_violation(snap):
    a=inspect_legend_pads(snap)
    p=a["best_violation"]
    if p is None:return None
    n=a["counts"].get("robust_component_pad_overlap",0)
    return Result("规则判定不符合",
        f"同面明确焊盘（{p['identity']}）、负极性阻焊开窗与正极性丝印均严格解析；"
        f"检出 {n} 处有保守内核的名义露铜焊盘丝印覆盖。"
        f"最大处 {p['side']} {p['ref'] or ''} {p['pin'] or ''} 重叠 {p['overlap_area_mm2']:.4f} mm²，"
        f"扣除 {p['margin_mm']:.4f} mm几何误差仍有 {p['robust_overlap_mm2']:.4f} mm²。"
        "建议将丝印避开该露铜焊盘或确认工艺例外；名义Gerber设计不符合，不判实际印刷或成品质量。",
        tuple(p["xy"]),f"{n} 处；最大重叠 {p['overlap_area_mm2']:.4f} mm²","丝印不得覆盖焊盘")
