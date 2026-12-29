"""Whole nominal CAD pad envelopes associated one-to-one with paste.
Does not infer the scope of all SMD pads, assembly fit, or via roles.
"""
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from pathlib import Path
import re
from shapely.errors import GEOSException
from .copper import _ordered,_shape
from .dfm_legend_pad import _trust
from .dfm_pad_master import match_master,SIDES
from .dfm_drill_report import review_drills
from .dfm_nominal import serious_warnings

GUARD=1e-6
BUDGET=250000

@dataclass(frozen=True)
class PastedPadResult:
    status:str
    count:int=0
    master_count:int=0
    holes:int=0
    lowest:float|None=None
    side:str=""
    xy:tuple|None=None
    reason:str=""

def _source_master(cu,master,side):
    """Independently check the source link that was established at import."""
    if not master or not cu.layer or not cu.layer.source or not master.source:
        return False
    try:
        _,ext,master_ext,role=SIDES[side]
        c,m=Path(cu.layer.source),Path(master.source)
        if (c.parent!=m.parent or c.stem.casefold()!=m.stem.casefold()
                or c.suffix.casefold()!=ext or m.suffix.casefold()!=master_ext):
            return False
        candidates=[p for p in c.parent.iterdir() if p.stem.casefold()==c.stem.casefold() and p.suffix.casefold()==".extrep"]
        if len(candidates)!=1:return False
        rep=candidates[0]
        if any(not p.is_file() or p.is_symlink() or getattr(p,"is_junction",lambda:False)() for p in (c,m,rep)):
            return False
        if not 0<rep.stat().st_size<=256<<10:return False
        roles=re.findall(r"(?im)^[ \t]*"+re.escape(master_ext)+r"[ \t]+([^\r\n]+)",rep.read_text(encoding="utf-8-sig",errors="replace"))
        return (len(roles)==1 and roles[0].strip().casefold()==role
                and not master.negative and master.file_polarity in ("","positive")
                and not serious_warnings(master) and not master.draws and not master.regions
                and bool(master.flashes) and all(o.polarity=="D" for o in master.flashes))
    except (OSError,ValueError,TypeError):return False

def _exact(o):
    f=_shape(o)
    if (f.approximate or f.core.is_empty or not f.core.is_valid
            or f.core.geom_type not in ("Point","LineString","Polygon")
            or not isfinite(f.radius) or f.radius<0
            or any(not isfinite(v) or abs(v)>1e5 for v in f.core.bounds)):
        raise ValueError("图元超出精确名义几何范围")
    return f

def _gap(a,b):
    d=a.core.distance(b.core)-a.radius-b.radius
    if not isfinite(d):raise ValueError("无效净距")
    return d

def exact_master_pads(cu,master,side):
    """Return copper shape index -> original complete CAD land, with no role inference."""
    if not _trust(cu,side,"copper","positive") or not _source_master(cu,master,side):
        raise ValueError("缺少明确同包CAD Pad Master与同面铜")
    match=match_master(master,cu.shapes)
    if not match.complete:raise ValueError("并非全部CAD主焊盘均有唯一铜图元")
    pads={}
    for i,g,m in match.matched:
        mf,cf=_exact(m),_exact(cu.shapes[i][1])
        # Never use area similarity alone. Keep the full source aperture,
        # even when later clear exposures would reduce the remaining area.
        if not g.is_valid or mf.radius!=cf.radius or not mf.core.equals(cf.core):
            raise ValueError("CAD与铜源焊盘外形不严格相同")
        pads[i]=mf
    return pads

def inspect(snap):
    board=snap.board
    if getattr(board,"preview_only_reason",None) or not getattr(board,"layers",None):
        return PastedPadResult("unknown",reason="仅预览或没有图层")
    try:
        from .dfm import collect
        orig=[l for l in board.layers if l.kind=="钻孔"]
        if not orig or any(serious_warnings(l) or l.negative or l.regions
                           or l.file_polarity not in ("","positive") for l in orig):
            raise ValueError("钻孔范围/极性有缺失")
        layers=review_drills(board);h=collect(layers)
        if len(h)!=sum(len(l.flashes)+len(l.draws) for l in orig):
            raise ValueError("已载入钻孔没有逐一覆盖")
        holes=[_exact(o) for l in layers for o in l.flashes+l.draws]
        if not holes or len(holes)!=len(h):raise ValueError("通孔几何不完整")
        whole=[];all_masters=0;tested=0
        for side in ("top","bottom"):
            paste=snap.face(side,"钢网")
            if paste.layer is None and side in board.explicit_empty_paste:continue
            if not _trust(paste,side,"paste","positive"):
                raise ValueError("同面钢网来源或覆盖不明确")
            cu=snap.face(side,"线路")
            master=board.reported_pad_masters.get(side)
            pad=[(mf,(mf.point.x,mf.point.y)) for mf in exact_master_pads(cu,master,side).values()]
            all_masters+=len(pad)
            objects=list(_ordered(paste.layer))
            if not objects or any(o.polarity!="D" for o in objects):
                raise ValueError("钢网不是完全正曝光")
            pf=[_exact(o) for o in objects]
            tested+=len(pf)*len(pad)+len(pf)*(len(pf)-1)//2+len(pf)*len(holes)
            if tested>BUDGET:raise ValueError("全量几何配对超出预算")
            if any(_gap(a,b)<=GUARD for a,b in combinations(pf,2)):
                raise ValueError("钢网开口接触或重叠，不能唯一分配")
            used=set()
            surfaces=[f.surface() for f,_ in pad]
            for f in pf:
                ids=[i for i,(m,_) in enumerate(pad) if _gap(f,m)<=GUARD]
                if len(ids)!=1 or ids[0] in used:
                    raise ValueError("开口与CAD焊盘不是严格一一对应")
                j=ids[0];m,xy=pad[j]
                # Inscribed exact-core/disk surfaces give a positive-area witness.
                # Erosion makes tangent or tiny numerical overlap insufficient.
                if f.surface().buffer(-GUARD).intersection(surfaces[j].buffer(-GUARD)).area<=GUARD**2:
                    raise ValueError("开口与焊盘无可靠内部交叠")
                used.add(j)
                d=min(_gap(m,ho) for ho in holes)
                whole.append((d,side,xy))
        if not whole:return PastedPadResult("na",master_count=all_masters,holes=len(holes),reason="明确无锡膏开口")
        d,side,xy=min(whole,key=lambda item:item[0])
        status="pass" if d>GUARD else "fail" if d<-GUARD else "unknown"
        return PastedPadResult(status,len(whole),all_masters,len(holes),d,side,xy,
            "仅覆盖已识别有锡膏开口的完整CAD焊盘；非全部普通SMD、过孔角色/塞孔或工艺验收。")
    except (ValueError,ArithmeticError,TypeError,KeyError,GEOSException,AttributeError) as exc:
        return PastedPadResult("unknown",reason=str(exc))
