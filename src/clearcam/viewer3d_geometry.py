"""WaveCAM adapter for SOP Studio's nominal board solid kernel.

No alternate Gerber parser: original outline, actual parsed drills and live PanelPlan
are inputs.  Only the lost X2 drill-source metadata is rechecked, not coordinates.
"""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from math import acos, ceil, isfinite, pi
from pathlib import Path
import json
import re

from .panelplan import measure_profile, copper_stack_error, COPPER_STACK_KINDS
from .panel_route_checks import certified_unit
from .viewer3d_mesh import _watertight_mesh

MAX_SAG_MM=.004
MAX_HOLES=8_000
MAX_MESH_POINTS=300_000

@dataclass(frozen=True)
class Thickness:
    value: float
    source: str
    layers: int|None
    sha256: str|None=None

    @property
    def label(self):
        return ("Gerber Job 名义板厚" if self.source=="job" else "手工参考板厚")+f" {self.value:g} mm"


def _read(path,limit):
    path=Path(path)
    if not path.is_file() or path.stat().st_size>limit:
        raise ValueError("源文件不可用或超过核验上限")
    return path.read_bytes()


def _layers(board):
    if error:=copper_stack_error(board.layers):
        raise ValueError(error)
    copper=[l for l in board.layers if l.kind in COPPER_STACK_KINDS]
    if not 2<=len(copper)<=32:
        raise ValueError("铜层叠序未确认；当前无法核验贯穿孔跨度")
    return len(copper)


def job_thickness(board):
    """Only accept one sibling Gerber Job for exactly the loaded copper/profile files.

    KiCad's Job declaration is nominal, not independent metrology. Missing/conflict
    becomes a manual *reference* thickness request rather than silent 1.6mm.
    """
    n=_layers(board)
    copper=[l for l in board.layers if l.kind in COPPER_STACK_KINDS]
    profiles=[l for l in board.layers if l.kind=="板框"]
    if not all(l.source for l in copper+profiles):return None
    sources={Path(l.source).resolve() for l in copper+profiles}
    roots={p.parent for p in sources}
    if len(roots)!=1:return None
    jobs=list(next(iter(roots)).glob("*.gbrjob"))
    if len(jobs)!=1:return None
    try:
        raw=_read(jobs[0],1_000_000)
        job=json.loads(raw.decode("utf-8-sig"))
        g=job["GeneralSpecs"]; t=g["BoardThickness"]
        if (job["Header"]["GenerationSoftware"]["Vendor"].lower()!="kicad"
                or type(t) not in (int,float) or not isfinite(t) or not 0<t<20
                or type(g["LayerNumber"]) is not int or g["LayerNumber"]!=n):
            return None
        declarations=[a for a in job["FilesAttributes"]
                      if a["FileFunction"].split(",")[0] in ("Copper","Profile")]
        listed=[a["Path"] for a in declarations]
        if (len(listed)!=len(sources) or any(Path(s).name!=s for s in listed)
                or set(listed)!={p.name for p in sources}):
            return None
        stack=[s for s in job["MaterialStackup"] if s["Type"] in ("Copper","Dielectric","SolderMask")]
        if (sum(s["Type"]=="Copper" for s in stack)!=n or any(
            type(s.get("Thickness")) not in (int,float) or not isfinite(s["Thickness"])
            or s["Thickness"]<=0 for s in stack)
            or abs(sum(s["Thickness"] for s in stack)-t)>1e-6):
            return None
        profile=measure_profile(board)
        size=g["Size"]
        if (abs(size["X"]-profile.bounds.width)>.25 or abs(size["Y"]-profile.bounds.height)>.25):
            return None
        return Thickness(float(t),"job",n,sha256(raw).hexdigest())
    except (ValueError,KeyError,TypeError,AttributeError,OSError):return None


def manual_thickness(board,value):
    if type(value) not in (int,float) or not isfinite(value) or not 0<value<20:
        raise ValueError("手工参考板厚必须大于0且小于20mm")
    return Thickness(float(value),"manual",_layers(board))


def _source_drill_evidence(layer,n):
    """Recover explicit mixed-plating/full-stack tool labels from source comments.

    Public WaveCAM preserves geometry but old readers do not interpret
    KiCad MixedPlating attributes. No depth guessed for legacy drill data.
    """
    if layer.drill_depth in ("blind","buried","unknown"):
        raise ValueError(f"{layer.name} 含非贯穿或未确认跨度的孔")
    explicit=layer.drill_depth=="through" and layer.drill_span==(1,n)
    if layer.drill_span is not None and layer.drill_span!=(1,n):
        raise ValueError(f"{layer.name} 钻孔跨度与铜层不一致")
    if layer.source is None:
        if explicit:return {},layer.drill_plated
        raise ValueError(f"{layer.name} 缺少可核验贯穿孔来源")
    raw=_read(layer.source,16*1024*1024)
    # Re-read only with the existing WaveCAM parser; reject changed source geometry.
    # Do not consume a new header from a drill file modified after import.
    from .excellon import parse_excellon
    current=parse_excellon(layer.source)
    if (current.draws,current.flashes,current.regions,current.negative)!=(layer.draws,layer.flashes,layer.regions,layer.negative):
        raise ValueError(f"{layer.name} 导入后源钻孔发生变化，请重新加载")
    text=raw.decode("utf-8-sig",errors="strict")
    # The source header is an exact declaration; not an inferred depth from filename.
    entries=re.findall(r"(?im)^\s*;\s*#@!\s*TF\.FileFunction,([^\r\n]+?)\s*$",text)
    claims=[]
    for entry in entries:
        p=[s.strip().lower() for s in entry.split(",")]
        if p[0] in ("mixedplating","plated","nonplated") and len(p)>=3:
            try:claims.append((int(p[1]),int(p[2])))
            except ValueError:raise ValueError(f"{layer.name} 的钻孔跨度声明无效")
    if claims and set(claims)!={(1,n)}:
        raise ValueError(f"{layer.name} 的钻孔跨度声明冲突")
    if not explicit and not claims:
        raise ValueError(f"{layer.name} 未声明贯穿孔跨度；保留2D查看、不推测孔深")
    pending=None; tools={}
    for line in text.splitlines():
        s=line.strip()
        if s in ("%","M95"):break
        attr=re.fullmatch(r";\s*#@!\s*TA\.AperFunction,(Plated|NonPlated),(PTH|NPTH)(?:,.*)?",s,re.I)
        if attr:
            pending=attr[1].lower()=="plated"
            if pending!=(attr[2].lower()=="pth"):raise ValueError("刀具镀层声明冲突")
        elif (m:=re.fullmatch(r"T(\d+).*C[\d.:]+",s,re.I)):
            code=int(m[1])
            if code in tools and tools[code]!=pending:raise ValueError("刀具镀层声明冲突")
            tools[code]=pending;pending=None
    return tools,layer.drill_plated


def _polygons(shape):
    parts=[shape] if shape.geom_type=="Polygon" else list(shape.geoms)
    if (shape.is_empty or not shape.is_valid or any(p.geom_type!="Polygon" or p.area<=0 for p in parts)):
        raise ValueError("板体布尔结果无效")
    return parts


def _rings(shape):
    return tuple(tuple(tuple(tuple(float(x) for x in p) for p in r.coords)
                       for r in (part.exterior,*part.interiors))
                 for part in _polygons(shape))


def _material(board,result):
    from shapely.geometry import Polygon,box,LineString
    from shapely.ops import unary_union
    if result is None:
        p=measure_profile(board)
        return certified_unit(board,p)
    p=result.plan
    if not p or p.export_block_reason or p.array_reference_only or p.pending_edge_bridges or p.preview_bridge_holes:
        raise ValueError("当前拼板尚无可核验保留板体，先修正拼板方案")
    if p.route_proof:
        rings=p.route_proof.contours
        if not rings:raise ValueError("拼板刀路没有保留轮廓")
        return Polygon([(q.x,q.y) for q in rings[0]], [[(q.x,q.y) for q in r] for r in rings[1:]])
    if not p.profile.rectangular:
        raise ValueError("异形拼板缺少闭合保留轮廓")
    if p.profile.export_block_reason:
        raise ValueError(p.profile.export_block_reason)
    # Rectangular certified panel has explicit nominal route slots; V scores
    # are not through cuts and are not subtracted from the substrate.
    slab=box(*p.panel)
    cuts=[LineString([(a.x,a.y),(b.x,b.y)]).buffer(p.cut_width/2,quad_segs=32)
          for a,b,k in p.cuts if k=="route"]
    return slab.difference(unary_union(cuts)) if cuts else slab


def board_geometry(source,thickness,result=None):
    from shapely.geometry import Point as ShPoint,LineString
    from shapely.ops import unary_union
    from shapely.strtree import STRtree
    if thickness.layers!=_layers(source):raise ValueError("板厚资料与当前层叠不一致")
    if not 0<thickness.value<20:raise ValueError("板厚无效")
    material=_material(source,result)
    original=[l for l in source.layers if l.kind=="钻孔"]
    if not original:raise ValueError("缺少原始钻孔层，不能判断是否无孔")
    proof={}
    for l in original:
        if l.negative or l.regions:raise ValueError("不支持负片或区域钻孔")
        evidence=_source_drill_evidence(l,thickness.layers)
        proof[(l.source,l.name)]=evidence
        if result is not None:
            # The private CAM parser can losslessly split one native through
            # drill source by plating AND purpose before panel transformation.
            # Re-derive those exact groups from original source, not by
            # accepting arbitrary generated names or trusting output metadata.
            from .panel_drills import split_native_through_drills
            groups=split_native_through_drills(source,l)
            for group in groups or ():
                tools,default=evidence
                codes={o.aperture.code for o in group.flashes+group.draws}
                if (group.source!=l.source or group.drill_depth!="through"
                        or type(group.drill_plated) is not bool
                        or any(tools.get(k,default) is not group.drill_plated for k in codes)):
                    raise ValueError("Split drill plating proof mismatch")
                key=(group.source,group.name)
                if key in proof:raise ValueError("Duplicate split drill evidence")
                proof[key]=({k:group.drill_plated for k in codes},group.drill_plated)
    board=result.board if result else source
    g=[];holes=[];vertex_count=0
    if sum(l.object_count for l in board.layers if l.kind=="钻孔")>MAX_HOLES:raise ValueError("板体孔槽超过轻量3D显示上限，请缩小阵列")
    for layer in board.layers:
        if layer.kind!="钻孔":continue
        if layer.negative or layer.regions:raise ValueError("不支持负片或区域钻孔")
        if result and layer.source is None and layer.name=="panel_drill" and layer.drill_depth=="through" and layer.drill_plated is False:
            tools,default={},False
        else:
            key=(layer.source,layer.name)
            if key not in proof:raise ValueError("Drill layer lacks original through-hole proof")
            tools,default=proof[key]
        for obj in [*layer.flashes,*layer.draws]:
            ap=obj.aperture;dia=ap.size_x
            if obj.polarity!="D" or not ap.is_round or not isfinite(dia) or dia<=0:
                raise ValueError("不支持的实体钻孔")
            if hasattr(obj,"start"):
                if obj.arc:raise ValueError("弧形钻槽尚不支持实体挖孔")
                a,b=(obj.start.x,obj.start.y),(obj.end.x,obj.end.y)
                if a==b:raise ValueError("零长度槽孔")
                kind,core="slot",LineString((a,b))
            else:
                a=b=(obj.center.x,obj.center.y);kind,core="round",ShPoint(a)
            q=max(4,ceil(pi/(4*acos(max(-1,min(1,1-MAX_SAG_MM/(dia/2)))))))
            shape=core.buffer(dia/2,quad_segs=q)
            if not material.covers(shape):
                raise ValueError(f"{layer.name} 钻孔部分超出名义板体，不能表示完整贯穿孔")
            ring=tuple(tuple(p) for p in shape.exterior.coords)
            vertex_count+=len(ring)
            if vertex_count>MAX_MESH_POINTS:raise ValueError("板体钻孔几何超过轻量3D显示上限")
            metal=tools.get(ap.code,default)
            g.append(shape);holes.append(dict(kind=kind,start_mm=a,end_mm=b,diameter_mm=dia,
                    plated=metal,ring=ring,layer=layer.name,tool=ap.code))
    if len(holes)>MAX_HOLES or sum(len(h["ring"]) for h in holes)>MAX_MESH_POINTS:
        raise ValueError("板体孔槽超过当前轻量3D显示上限，请缩小阵列")
    tree=STRtree(g)
    if any(any(j>i for j in tree.query(shape,predicate="intersects")) for i,shape in enumerate(g)):
        raise ValueError("钻孔轮廓重叠，不能将其冒充独立贯穿孔")
    cut=material.difference(unary_union(g))
    polygons=_polygons(cut)
    before=sum(len(p.interiors) for p in _polygons(material))
    if sum(len(p.interiors) for p in polygons)!=before+len(holes):
        raise ValueError("实体钻孔环数与来源不一致")
    if abs((material.area-cut.area)-sum(s.area for s in g))>1e-6:
        raise ValueError("实体钻孔面积核验失败")
    if sum(len(r.coords) for poly in polygons for r in (poly.exterior,*poly.interiors))>MAX_MESH_POINTS:
        raise ValueError("板体三角网格超过轻量3D显示上限")
    mesh=_watertight_mesh(polygons,thickness.value)
    counts=Counter(h["kind"] for h in holes)
    metal=Counter("plated" if h["plated"] is True else "nonplated" if h["plated"] is False else "unknown" for h in holes)
    return dict(bounds=material.bounds,polygons=_rings(cut),profile_polygons=_rings(material),
                holes=holes,through_count=len(holes),drill_counts=dict(counts),plating_counts=dict(metal),
                thickness=thickness.value,thickness_declared=thickness.source=="job",
                thickness_label=thickness.label,nominal_thickness_evidence=dict(source=thickness.source,
                    sha256=thickness.sha256,measured=False),curve_sag_mm=MAX_SAG_MM,solid_mesh=mesh,
                material_area_mm2=cut.area,removed_area_mm2=material.area-cut.area,
                production_approved=False)
