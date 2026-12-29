"""Exact local Altium DRR/LDP association, no inference from aperture diameter.
Metadata is review-only; original drill export remains unchanged."""
from collections import Counter
from copy import copy
from pathlib import Path
import math,re
from .dfm_nominal import serious_warnings
from .model import Board,Draw
from .measure import board_holes

ROW=re.compile(r"^\s*T(\d+)\s+(?:([0-9.]+)mil\s*\(([0-9.]+)mm\)|([0-9.]+)mm\s*\(([0-9.]+)mil\))\s+.*?\b(Round|Slot)\s+(\d+)\s+(PTH|NPTH)\b",re.I)
HEADER=re.compile(r"^\s*ASCII (RoundHoles|SlotHoles) File\s*:\s*(.+?)\s*$",re.I)

def _read(p):
    if not p.is_file() or p.is_symlink() or not 0<p.stat().st_size<=1024*1024:return ""
    return p.read_bytes().decode("ascii","replace")

def _associated_files(source,suffix):
    # A compound round/slot NC report may have a different filename stem.
    # Only an exact internal file declaration and tool inventory can associate it.
    try:
        paths=[p for p in source.parent.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower()==suffix]
        return paths if len(paths)<=32 else []
    except OSError:return []

def parse_drr(text,filename,layer):
    if (layer.negative or layer.regions or serious_warnings(layer) or
            layer.file_polarity not in ("","positive") or bool(layer.flashes)==bool(layer.draws)):return {}
    try:
        layer.verified_paint_order()
    except ValueError:return {}
    slot=bool(layer.draws)
    if slot and not straight_slots(layer):return {}
    kind_name="slot" if slot else "round"
    header_name="slotholes" if slot else "roundholes"
    objects=layer.draws if slot else layer.flashes
    headers=[];table={};total=None
    for line in text.splitlines():
        h=HEADER.match(line)
        if h:
            headers.append((h.group(1).casefold(),h.group(2).strip().casefold()))
            continue
        m=ROW.match(line)
        if m:
            tool=int(m[1]);value=float(m[3] or m[4]);kind=m[6].lower();count=int(m[7]);plated=m[8].upper()=="PTH"
            if tool in table or not math.isfinite(value) or value<=0 or count<=0:return {}
            table[tool]=(value,count,plated,kind)
        elif re.match(r"^\s*T\d+\s",line):return {}
        elif (m:=re.match(r"^\s*Totals\s+(\d+)\s*$",line,re.I)):
            if total is not None:return {}
            total=int(m[1])
    if (headers.count((header_name,filename.casefold()))!=1 or
            sum(k==header_name for k,_ in headers)!=1 or
            sum(k=="roundholes" for k,_ in headers)>1 or
            sum(k=="slotholes" for k,_ in headers)>1 or not table):return {}
    if any(v[3]=="slot" for v in table.values()) and not any(k=="slotholes" for k,_ in headers):return {}
    if total is not None and total!=sum(v[1] for v in table.values()):return {}
    matched={tool:v for tool,v in table.items() if v[3]==kind_name}
    counts=Counter(f.aperture.code for f in objects)
    if set(counts)!=set(matched):return {}
    for f in objects:
        size,n,plated,_=matched[f.aperture.code]
        if (f.polarity!="D" or not f.aperture.is_round or f.aperture.macro_geometry or
                abs(f.aperture.size_x-size)>.005001 or counts[f.aperture.code]!=n):return {}
        if layer.drill_plated is not None and layer.drill_plated!=plated:return {}
    return {tool:v[2] for tool,v in matched.items()}

def straight_slots(layer):
    """Strict independent, positive straight round-tool capsule paths."""
    if not layer.draws or layer.flashes or layer.regions or layer.negative or serious_warnings(layer):return False
    if any(d.arc or d.center is not None or d.polarity!="D" or d.start==d.end or
           not d.aperture.is_round or d.aperture.hole or d.aperture.macro_name or
           d.aperture.macro_geometry or d.aperture.macro_parameters or
           d.aperture.size_y not in (None,d.aperture.size_x) or d.aperture.size_x<=0 or
           not all(map(math.isfinite,(d.start.x,d.start.y,d.end.x,d.end.y,d.aperture.size_x)))
           for d in layer.draws):return False
    return len(list(board_holes(Board(layers=[layer]))))==len(layer.draws)

def ldp_through(text,filename,*,slot=False):
    matches=[]
    for line in text.splitlines():
        if not line.startswith("LayersSetName="):continue
        pairs={}
        for field in line.split("|"):
            key,sep,value=field.partition("=")
            if not sep or key in pairs:pairs={};break
            pairs[key]=value
        if pairs.get("DrillFile","").casefold()==filename.casefold():
            matches.append(pairs)
    return bool(len(matches)==1 and matches[0].get("LayersSetName","").casefold()==("top_bot_slot_holes" if slot else "top_bot_thru_holes") and
                matches[0].get("DrillLayers","").casefold()=="gtl,gbl")

def associate_reports(board):
    copper=[l for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路")]
    two=sorted(l.kind for l in copper)==sorted(("顶层线路","底层线路"))
    for layer in board.layers:
        if layer.kind!="钻孔" or not layer.source:continue
        source=Path(layer.source)
        files=_associated_files(source,".drr")
        try:
            matches=[d for path in files if (d:=parse_drr(_read(path),source.name,layer))]
            if len(matches)!=1:continue
            layer.reported_drill_plating=matches[0]
            paths=[path for path in _associated_files(source,".ldp") if ldp_through(_read(path),source.name,slot=bool(layer.draws))]
            # Never infer blind/buried or an unknown stack from a generic report.
            layer.reported_drill_through=bool(two and len(paths)==1 and
               ldp_through(_read(paths[0]),source.name,slot=bool(layer.draws)) and layer.drill_depth in ("","through") and
               layer.drill_span in (None,(1,2)) and
               all(x.copper_level in (None,1 if x.kind=="顶层线路" else 2) for x in copper))
        except (OSError,ValueError,TypeError,OverflowError):continue

def plating(layer,flash):
    code=flash.aperture.code
    native=layer.native_drill_plating
    if code in native and native[code] is None:return None
    values=[v for v in (layer.drill_plated,native.get(code),layer.reported_drill_plating.get(code)) if v is not None]
    return values[0] if values and all(v==values[0] for v in values) else None

def review_drills(board):
    out=[]
    for original in board.layers:
        if original.kind!="钻孔":continue
        if not original.reported_drill_plating and not original.native_drill_plating or original.regions:
            out.append(original);continue
        for value in (True,False,None):
            flashes=[f for f in original.flashes if plating(original,f) is value]
            draws=[d for d in original.draws if plating(original,d) is value]
            if not flashes and not draws:continue
            l=copy(original)
            kind="KiCad" if original.native_drill_plating else "DRR"
            l.name=original.name+" / "+kind+(" PTH" if value is True else " NPTH" if value is False else " 未知镀性")
            l.flashes=flashes;l.draws=draws;l.drill_plated=value;l.native_paint_order=None
            l._bounds_snapshot=None;l.render_cache=None
            if original.reported_drill_through:l.drill_span=(1,2);l.drill_depth="through"
            if value is None:l.drill_depth="unknown"
            # Keep original X2 declaration if it exists; conflict was rejected.
            out.append(l)
    return out

def review_drill_geometry(board):
    """Review-only, disjoint source geometry views; never drop unsupported routes."""
    out=[]
    for original in review_drills(board):
        if (not original.flashes or not original.draws or original.negative or original.regions
                or serious_warnings(original) or original.file_polarity not in ("","positive")
                or any(o.polarity!="D" for o in original.flashes+original.draws)):
            out.append(original);continue
        for shape,flashes,draws in (("圆孔",original.flashes,[]),("槽孔",[],original.draws)):
            l=copy(original);l.name=original.name+" / "+shape
            l.flashes=flashes;l.draws=draws;l.native_paint_order=None
            l._bounds_snapshot=None;l.render_cache=None
            out.append(l)
    return out

def native_mixed_through(layer,start,end):
    return (layer.native_drill_dialect=="kicad_mixed" and layer.drill_depth=="through"
            and layer.drill_span==(start,end) and layer.file_function==("mixedplating",str(start),str(end))
            and bool(layer.flashes or layer.draws)
            and all(layer.native_drill_plating.get(o.aperture.code) is True and plating(layer,o) is True
                    for o in layer.flashes+layer.draws))

def verified_native_slots(layer,n):
    return (layer.native_drill_dialect in ("kicad_mixed","kicad_single","wavecam_single")
            and layer.drill_depth=="through" and layer.drill_span==(1,n)
            and straight_slots(layer) and all(plating(layer,o) is not None for o in layer.draws)
            and all(layer.native_drill_plating.get(o.aperture.code) is plating(layer,o) for o in layer.draws))

def review_copper(board):
    layers=[l for l in board.layers if l.kind in ("顶层线路","底层线路","内层线路")]
    if (len(layers)==2 and any(l.reported_drill_through for l in board.layers if l.kind=="钻孔")):
        result=[]
        for original in layers:
            l=copy(original);l.copper_level=1 if original.kind=="顶层线路" else 2
            result.append(l)
        return result
    return layers



def native_via_inventory(board):
    """Complete or partial declared KiCad ViaDrill source evidence only.
    No assumption that nominal tool diameter is the inspected finished hole."""
    from .model import Flash
    from .dfm import collect
    layers=[l for l in board.layers if l.kind=="钻孔"]
    if not any(l.native_drill_dialect for l in layers):return None
    copper=review_copper(board);n=len(copper)
    complete=(n>=2 and {l.copper_level for l in copper}==set(range(1,n+1))
              and sum(l.kind=="顶层线路" and l.copper_level==1 for l in copper)==1
              and sum(l.kind=="底层线路" and l.copper_level==n for l in copper)==1)
    vias=[];unknown=0;component=0;npth=0
    for l in layers:
        objects=l.flashes+l.draws
        if (not l.native_drill_dialect or l.negative or serious_warnings(l) or l.regions
                or l.file_polarity not in ("","positive")):
            unknown+=l.object_count;complete=False;continue
        for o in objects:
            typ=l.native_drill_function.get(o.aperture.code)
            plated=plating(l,o)
            if o.polarity!="D" or plated is None:
                unknown+=1;continue
            if plated is False:
                if typ=="via":unknown+=1
                else:npth+=1
                continue
            if typ=="component":
                component+=1;continue
            if (typ!="via" or not isinstance(o,Flash) or l.drill_depth!="through" or l.drill_span!=(1,n)
                or not o.aperture.is_round or o.aperture.hole or o.aperture.macro_geometry
                or not math.isfinite(o.aperture.size_x) or o.aperture.size_x<=0
                or not all(map(math.isfinite,(o.center.x,o.center.y)))):
                unknown+=1;continue
            vias.append((o,l.name))
    complete=bool(complete and not unknown and vias)
    if complete:
        try:collect(review_drills(board))
        except (ValueError,ArithmeticError,TypeError):complete=False
    return dict(vias=vias,unknown=unknown,component=component,npth=npth,complete=complete)


def npth_pad_evidence(snapshot,board):
    """Confirmed NPTH identity from DRR or X2; actual copper geometry only."""
    from shapely import Point,STRtree
    from shapely.errors import GEOSException
    from .model import Flash
    from .dfm_company import Result,CANDIDATE
    drilled=[l for l in board.layers if l.kind=="钻孔"]
    if not drilled:return None
    declared=[];unknown=0;pth=0
    for l in drilled:
        if l.negative or serious_warnings(l) or l.draws or l.regions:
            unknown+=l.object_count;continue
        for f in l.flashes:
            v=plating(l,f)
            if not f.aperture.is_round or f.polarity!="D" or v is None:
                unknown+=1;continue
            if v:pth+=1
            else:declared.append(f)
    if not declared:return None
    min_gap=None;violations=[];coverage=True
    for l in board.layers:
        if l.kind not in ("顶层线路","底层线路","内层线路"):continue
        g=snapshot.layer(l.kind)
        coverage=coverage and g.complete and g.layer is l
        if not g.shapes:continue
        copper=[x for x,_ in g.shapes];tree=STRtree(copper)
        for f in declared:
            point=Point(f.center.x,f.center.y);hole=point.buffer(f.aperture.size_x/2)
            try:
                ids=tree.query(hole,predicate="intersects")
                if len(ids):
                    # Only a matching centered copper flash proves a pad
                    # candidate; route/plane overlap is separate evidence.
                    for i in ids:
                        shape,obj=g.shapes[int(i)]
                        if isinstance(obj,Flash) and math.hypot(obj.center.x-f.center.x,obj.center.y-f.center.y)<=.00001 and shape.area>0:
                            violations.append((f.center.x,f.center.y,l.name))
                h=copper[int(tree.nearest(hole))]
                d=hole.distance(h)
                if min_gap is None or d<min_gap[0]:min_gap=(d,(f.center.x,f.center.y))
            except (ValueError,GEOSException):coverage=False
    if min_gap is None:return None
    return Result(CANDIDATE if violations else "已实测·待补证据",
        f"钻孔来源明确：PTH {pth} 个、NPTH {len(declared)} 个、未知 {unknown} 个；NPTH同心铜盘候选 {len(violations)} 处；铜层覆盖 {'完整' if coverage else '不完整'}。实际用途、特殊接地/机械设计及CAD属性仍需核。",
        violations[0][:2] if violations else min_gap[1],
        f"{min_gap[0]:.3f} mm；同心铜盘候选 {len(violations)} 处","NPTH 下不应有铜层 Pad")


def npth_confirmed_pad_violation(snapshot,board):
    """Prove nominal clause violation only from exact CAD pad identity and
    explicit, uniquely matched non-plated drill metadata. Do not assume use."""
    from shapely import Point
    from shapely.errors import GEOSException
    from collections import defaultdict
    from .dfm_company import Result
    from .dfm_pad_master import match_master
    from .dfm import circles
    from .model import Flash
    def key(x,y):return (round(x,5),round(y,5))
    hits=defaultdict(list)
    for l in board.layers:
        if l.kind!="钻孔":continue
        if not circles(l):return None
        for h in l.flashes:
            hits[key(h.center.x,h.center.y)].append((h,plating(l,h)))
    bad=[]
    try:
        for side,master in board.reported_pad_masters.items():
            cu=snapshot.face(side,"线路")
            if not cu.complete or not cu.layer or cu.layer.file_polarity not in ("","positive"):continue
            m=match_master(master,cu.shapes)
            if not m.complete:continue
            for index,_,f in m.matched:
                # Use surviving actual copper, not the master reference shape.
                g=cu.shapes[index][0]
                p=(f.center.x,f.center.y)
                h=[(o,v) for o,v in hits[key(*p)] if math.hypot(o.center.x-p[0],o.center.y-p[1])<=1e-5]
                if len(h)!=1 or h[0][1] is not False:continue
                o=h[0][0]
                # Positive pad copper remains outside the actual nominal hole.
                # Enlarge the drill by the geometric uncertainty, never treat
                # barely touching or copper fully removed by drilling as proof.
                margin=max(.0001,2*cu.approximation_mm)
                hole=Point(o.center.x,o.center.y).buffer(o.aperture.size_x/2+margin,quad_segs=48)
                if not g.covers(hole):continue
                remain=g.difference(hole).buffer(-margin)
                if remain.is_empty or remain.area<=1e-7:continue
                bad.append((side,p,remain.area,o.aperture.size_x))
    except (ValueError,ArithmeticError,GEOSException):return None
    if not bad:return None
    side,p,area,d=bad[0]
    return Result("规则判定不符合",f"明确NPTH钻孔与同面完整CAD Pad Master及实际铜面逐一同心匹配，证实 {len(bad)} 处层面铜焊盘仍有保守剩余铜；首处 {side} 孔径 {d:.3f} mm，保守剩余铜 {area:.4f} mm²。按原条款NPTH孔下不得有铜层Pad判名义设计不符合；如有特殊设计，需走工艺例外批准，非实物判废。",p,f"{len(bad)} 处；孔径 {d:.3f} mm","NPTH 下不应有铜层 Pad")
