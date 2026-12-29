"""Confirmed pad-to-board-boundary evidence; no inference from an ambiguous keepout."""
from pathlib import Path
from math import isfinite
import re

from .dfm_company import Result,CANDIDATE
from .dfm_legend_pad import _trust,_role,_ORDINARY
from .dfm_pad_master import match_master
from .model import Flash


def _legacy_keepout(layer):
    if not layer.source:
        return False
    p=Path(layer.source)
    if p.suffix.casefold()!=".gko":
        return False
    try:
        files=[x for x in p.parent.iterdir() if x.stem.casefold()==p.stem.casefold() and x.suffix.casefold()==".extrep"]
        if len(files)!=1 or not files[0].is_file() or files[0].is_symlink() or getattr(files[0],"is_junction",lambda:False)() or not 0<files[0].stat().st_size<=256<<10:
            return False
        roles=re.findall(r"(?im)^[ \t]*\.gko[ \t]+([^\r\n]+)",files[0].read_text(encoding="utf-8-sig",errors="replace"))
        return len(roles)==1 and roles[0].strip().casefold()=="keepoutlayer"
    except (OSError,ValueError):
        return False


def boundary_kind(snap):
    """Distinguish explicit manufacturing source from named keepout and guessed layers."""
    b=snap.board
    if not snap.outline or snap.profile is None:
        return "轮廓不可用",False
    confirmed=b.confirmed_dfm_profile
    if confirmed is not None:
        return "已确认生产Profile",not snap.outline[2][0]
    layers=[l for l in b.layers if l.kind=="板框"]
    explicit=[l for l in layers if l.file_function[:1]==("profile",)]
    if len(explicit)==1 and explicit[0].file_polarity=="positive":
        return "Gerber X2 Profile",not snap.outline[2][0]
    if len(layers)==1 and not layers[0].file_function and _legacy_keepout(layers[0]):
        return "同包EXTREP声明KeepOutLayer（非生产Profile）",False
    return "名义轮廓（角色未确认）",False


def pad_edge_evidence(snap,minimum):
    if not snap.outline or snap.profile is None or snap.boundary is None:
        return None
    if type(minimum) not in (int,float) or not isfinite(minimum) or minimum<=0:
        return None
    role,strict=boundary_kind(snap)
    closure=snap.outline[2]
    points=[];unknown=0
    for side in ("top","bottom"):
        cu=snap.face(side,"线路")
        if not _trust(cu,side,"copper","positive"):
            continue
        master=snap.board.reported_pad_masters.get(side)
        ids=set()
        if master is not None:
            m=match_master(master,cu.shapes)
            if m.complete:ids={i for i,_,_ in m.matched}
        for i,(shape,o) in enumerate(cu.shapes):
            if not isinstance(o,Flash):continue
            r=_role(o)
            identity="X2普通焊盘" if r in _ORDINARY else "同包CAD Pad Master" if not r and i in ids else None
            if not identity:
                unknown+=1;continue
            # A valid geometric witness must actually be inside the nominal board.
            # Crossing/outer copper is deliberately handled by the existing general copper check.
            if not snap.profile.covers(shape):
                unknown+=1;continue
            d=float(shape.distance(snap.boundary))
            if not isfinite(d):
                unknown+=1;continue
            guard=.006+cu.approximation_mm+closure[1]
            points.append((d,guard,side,(o.center.x,o.center.y),identity))
    if not points:return None
    best=min(points,key=lambda q:q[0])
    bad=[q for q in points if q[0]+q[1]<minimum]
    decisive=bool(bad and strict)
    # One robust violation suffices only with verified, closed production profile.
    # Lack of violations does not establish other parts of the broader keepout clause.
    witness=min(bad,key=lambda q:q[0]+q[1]) if bad else best
    val,guard,side,point,identity=witness
    note=f"{role}；{len(points)} 个有明确来源焊盘名义实测，{len(bad)} 个计入保守误差后低于焊盘最低 {minimum:g} mm；{side} {identity} 最小证据 {val:.3f} mm，误差预算 {guard:.3f} mm；另 {unknown} 个身份/边界未确认。"
    if closure[0]:note+=f"轮廓有 {closure[0]} 处虚拟微缝闭合，最大 {closure[1]:.3f} mm，不能用于制造硬判。"
    if decisive:
        note+="已确认闭合Profile下的名义焊盘板边距不符合；不认定实际制造缺陷。"
    else:note+="仍须确认真实生产板框/其余禁布区，非整项通过。"
    return Result("规则判定不符合" if decisive else CANDIDATE if bad else "已实测·待补证据",note,point,f"焊盘 {val:.3f} mm；{len(bad)} 个低于限值",f"焊盘≥{minimum:g} mm")

