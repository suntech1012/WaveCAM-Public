"""Report-declared CAD pad artwork, review only: never manufacture or infer pin roles."""
from collections import defaultdict
from pathlib import Path
from dataclasses import dataclass,field
import math,re
from .model import Flash
from .dfm_nominal import serious_warnings

SIDES={"top":("顶层线路",".gtl",".gpt","top pad master"),"bottom":("底层线路",".gbl",".gpb","bottom pad master")}

def associate_pad_masters(board):
    from .gerber import parse_gerber
    for side,(kind,cu,ext,role) in SIDES.items():
        layers=[l for l in board.layers if l.kind==kind]
        if len(layers)!=1 or not layers[0].source:continue
        src=Path(layers[0].source)
        if src.suffix.lower()!=cu:continue
        try:
            found=defaultdict(list)
            for f in src.parent.iterdir():
                if f.stem.casefold()==src.stem.casefold() and f.suffix.lower() in (ext,".extrep"):
                    found[f.suffix.lower()].append(f)
            if len(found[ext])!=1 or len(found[".extrep"])!=1:continue
            master,report=found[ext][0],found[".extrep"][0]
            if any(not f.is_file() or f.is_symlink() or getattr(f,"is_junction",lambda:False)() for f in (master,report)):continue
            if not (0<master.stat().st_size<=4<<20 and 0<report.stat().st_size<=256<<10):continue
            roles=re.findall(r"(?im)^[ \t]*"+re.escape(ext)+r"[ \t]+([^\r\n]+)", report.read_text(encoding="utf-8-sig",errors="replace"))
            if len(roles)!=1 or roles[0].strip().casefold()!=role:continue
            layer=parse_gerber(master)
            if (layer.negative or layer.file_polarity not in ("","positive") or serious_warnings(layer) or layer.draws or layer.regions or not 0<len(layer.flashes)<=30000 or any(f.polarity!="D" for f in layer.flashes)):continue
            layer.verified_paint_order()
            board.reported_pad_masters[side]=layer
        except (OSError,ValueError,TypeError,OverflowError):continue

@dataclass
class PadMatch:
    count:int=0
    matched:list=field(default_factory=list) # (index in copper candidates, master surface, master flash)
    complete:bool=False

def match_master(layer,copper):
    """Copper is (surviving surface, flash). All master pads must uniquely match.
    Partial counts are diagnostic only. No automatic offsets, scaling or rotation."""
    from .copper import _shape
    from shapely.errors import GEOSException
    result=PadMatch(count=len(layer.flashes))
    index=defaultdict(list)
    def key(f):return (round(f.center.x,5),round(f.center.y,5))
    try:
        for i,(g,f) in enumerate(copper):
            if isinstance(f,Flash): index[key(f)].append((i,g,f))
        used=set();seen=set()
        for f in layer.flashes:
            k=key(f)
            if k in seen:continue
            seen.add(k)
            g=_shape(f).surface()
            if g.is_empty or not g.is_valid or g.area<=0:continue
            hits=[]
            for i,h,cf in index[k]:
                if math.hypot(f.center.x-cf.center.x,f.center.y-cf.center.y)>1e-5:continue
                if not h.is_empty and h.is_valid and g.symmetric_difference(h).area<=max(1e-5,g.area*.001):
                    hits.append(i)
            if len(hits)==1 and hits[0] not in used:
                used.add(hits[0]);result.matched.append((hits[0],g,f))
        result.complete=result.count==len(result.matched) and result.count>0
    except (ValueError,ArithmeticError,GEOSException):result.complete=False
    return result

def measure_master(snapshot):
    """Dimensions are measured nominal pad envelopes, not lead fit or assembly."""
    from .dfm_company import Result
    if not snapshot.board.reported_pad_masters:return None
    rows=[]; min_dim=None
    for side,layer in snapshot.board.reported_pad_masters.items():
        cu=snapshot.face(side,"线路")
        if not cu.complete:
            rows.append(f"{side}: 铜面解析不完整");continue
        result=match_master(layer,cu.shapes)
        rows.append(f"{side}: {len(result.matched)}/{result.count} 精确匹配")
        if not result.complete:continue
        for _,g,f in result.matched:
            x,y,u,v=g.bounds
            candidate=(min(u-x,v-y),(f.center.x,f.center.y))
            if min_dim is None or candidate[0]<min_dim[0]:min_dim=candidate
    note="；".join(rows)+"。仅核验报告声明的CAD焊盘名义外形；未证明组件引脚、封装规格或装配范围。"
    if min_dim:return Result("已实测·待补证据",note,min_dim[1],f"最小外包短边 {min_dim[0]:.3f} mm",None)
    return Result("待补证据",note)
