"""Same-export straight/arc design profile from CAD + declared Gerber Job.
No mechanical product approval or physical manufactured board certification.
"""
import json
import math
from pathlib import Path
import re
from .dfm_cad_pad_envelope import bound_design
from .dfm_kicad_cad import _fields, _one, _number
from .dfm_design_via import _job
from .dfm_nominal import serious_warnings, ARC_ERROR
from .dfm_company import Result


def _require(ok):
    if not ok:
        raise ValueError("Profile evidence incomplete or inconsistent")


def _edge(a,b):
    return tuple(sorted((a,b)))


def _point(node, origin):
    _require(len(node)==3)
    x,y=(_number(v) for v in node[1:])
    return (round(x-origin[0],6),round(origin[1]-y,6))


def _non_profile_rule_area(node):
    # KiCad's unfilled, zero-net keepout zone is a design constraint,
    # not an Edge.Cuts graphic. Its applicability is a separate DFM rule.
    return (node[0]=="zone" and _fields(node,"net")==[["net","0"]]
            and len(_fields(node,"keepout"))==1
            and not _fields(node,"filled_polygon") and not _fields(node,"fill_segments"))


def _line(a,b):
    _require(a!=b)
    return ("line",_edge(a,b),None)


def _cad_segments(root, origin):
    result=[]
    for node in _fields(root,"footprint"):
        for child in node[1:]:
            if isinstance(child,list) and child and any(f[1:]==["Edge.Cuts"] for f in _fields(child,"layer")):
                if not _non_profile_rule_area(child):
                    raise ValueError("footprint cutout outside scope")
    for node in root[1:]:
        if not isinstance(node,list) or not node or not any(f[1:]==["Edge.Cuts"] for f in _fields(node,"layer")):
            continue
        if _non_profile_rule_area(node):continue
        _require(node[0] in ("gr_rect","gr_line","gr_arc"))
        _require(not any(f[1:]!=["no"] for f in _fields(node,"fill")))
        a,b=(_point(_one(node,k),origin) for k in ("start","end"))
        if node[0]=="gr_rect":
            _require(a[0]!=b[0] and a[1]!=b[1]);c=(a[0],b[1]);d=(b[0],a[1])
            result.extend((_line(a,c),_line(c,b),_line(b,d),_line(d,a)))
        elif node[0]=="gr_line":result.append(_line(a,b))
        else:
            mid=_point(_one(node,"mid"),origin)
            _require(len({a,b,mid})==3 and abs((mid[0]-a[0])*(b[1]-a[1])-(mid[1]-a[1])*(b[0]-a[0]))>1e-10)
            result.append(("arc",_edge(a,b),mid))
    _require(3<=len(result)<=128 and len({(x[0],x[1]) for x in result})==len(result))
    return result


def _source_segment(d):
    a=tuple(round(v,6) for v in (d.start.x,d.start.y));b=tuple(round(v,6) for v in (d.end.x,d.end.y))
    if not d.arc:
        _require(d.center is None)
        return _line(a,b),[a,b]
    _require(d.center is not None and a!=b)
    x,y=d.center.x,d.center.y
    _require(math.isfinite(x) and math.isfinite(y))
    ra=math.hypot(d.start.x-x,d.start.y-y);rb=math.hypot(d.end.x-x,d.end.y-y)
    _require(ra>1e-6 and abs(ra-rb)<=1e-6)
    theta=math.atan2(d.start.y-y,d.start.x-x)
    end=math.atan2(d.end.y-y,d.end.x-x)
    tau=2*math.pi;direction=-1 if d.clockwise else 1
    sweep=(direction*(end-theta))%tau
    _require(0<sweep<tau-1e-8)
    half=theta+direction*sweep/2
    mid=(x+ra*math.cos(half),y+ra*math.sin(half))
    extrema=[a,b]
    for angle in (0,math.pi/2,math.pi,3*math.pi/2):
        if (direction*(angle-theta))%tau<=sweep+1e-12:
            extrema.append((x+ra*math.cos(angle),y+ra*math.sin(angle)))
    return ("arc",_edge(a,b),mid),extrema


def _match_segments(source,cad):
    _require(len(source)==len(cad) and len(source)==len({(x[0],x[1]) for x in source}))
    expected={(kind,end):mid for kind,end,mid in cad}
    for kind,end,mid in source:
        _require((kind,end) in expected)
        if kind=="arc":
            prior=expected[(kind,end)]
            # KiCad three-point arc mid values and source coordinate grid
            # are rounded decimals; match analytic half-sweep, not polyline.
            _require(max(abs(a-b) for a,b in zip(mid,prior))<=1e-6)
    adjacency={}
    for _,(a,b),_ in source:
        adjacency.setdefault(a,set()).add(b);adjacency.setdefault(b,set()).add(a)
    _require(len(adjacency)==len(source) and all(len(v)==2 for v in adjacency.values()))
    seen=set();pending=[next(iter(adjacency))]
    while pending:
        v=pending.pop()
        if v in seen:continue
        seen.add(v);pending.extend(adjacency[v]-seen)
    _require(len(seen)==len(adjacency))
    return set(adjacency)


def prove_design_profile(snap, inv, evidence=None):
    evidence=evidence or {}
    if not inv or not inv.get("enabled") or not inv.get("complete") or not inv.get("via_job_sha"):
        return None
    try:
        board=snap.board
        _require(not board.preview_only_reason and snap.outline and snap.profile is not None
                 and not snap.outline[2][0] and len(snap.outline[0])==1)
        _require(not evidence.get("stale") and not evidence.get("conflict"))
        root,origin=bound_design(board,inv)
        _,folder,version=_job(board,inv)
        report=board.reported_job
        for key in ("board_revision","cad_workbook_revision"):
            if key in evidence:_require(report.get("revision") and evidence[key]==report["revision"])
        layers=[l for l in board.layers if l.kind=="板框"]
        _require(len(layers)==1)
        layer=layers[0]
        _require((board.confirmed_dfm_profile is None or board.confirmed_dfm_profile is layer)
                 and layer.source and Path(layer.source).parent==folder and layer.file_function==("profile","np")
                 and layer.file_polarity in ("","positive") and not layer.negative and not serious_warnings(layer)
                 and not layer.regions and not layer.flashes and 3<=len(layer.draws)<=128)
        layer.verified_paint_order()
        job=json.loads((folder/report["file"]).read_text(encoding="utf-8-sig"))
        rows=[row for row in job["FilesAttributes"] if row["FileFunction"].split(",")[0].casefold()=="profile"]
        _require(len(rows)==1 and rows[0]["Path"]==Path(layer.source).name
                 and rows[0]["FilePolarity"].casefold()=="positive"
                 and rows[0]["FileFunction"].casefold() in ("profile","profile,np"))
        raw=Path(layer.source).read_text(encoding="utf-8-sig")
        tags=re.findall(r"%TF\.GenerationSoftware,([^*]+)\*%",raw,re.I)
        _require(len(tags)==1 and tags[0].casefold()==f"kicad,pcbnew,{version}".casefold())
        functions=re.findall(r"%TF\.FileFunction,([^*]+)\*%",raw,re.I)
        _require(len(functions)==1 and functions[0].casefold()=="profile,np")
        polarity=re.findall(r"%TF\.FilePolarity,([^*]+)\*%",raw,re.I)
        _require(not polarity or [v.casefold() for v in polarity]==["positive"])
        prj=job["GeneralSpecs"]["ProjectId"]
        ids=re.findall(r"%TF\.ProjectId,([^*]+)\*%",raw,re.I)
        _require(len(ids)==1 and ids[0].split(",")==[prj[k] for k in ("Name","GUID","Revision")])
        segments=[];extrema=[]
        for d in layer.draws:
            ap=d.aperture
            _require(d.polarity=="D" and ap.is_round and not ap.macro_geometry
                     and not ap.macro_name and not ap.macro_parameters and ap.pad_function.upper()=="PROFILE"
                     and all(math.isfinite(v) for v in (d.start.x,d.start.y,d.end.x,d.end.y,ap.size_x)) and ap.size_x>0)
            segment,points=_source_segment(d);segments.append(segment);extrema.extend(points)
        vertices=_match_segments(segments,_cad_segments(root,origin))
        arcs=sum(kind=="arc" for kind,_,_ in segments)
        xs={x for x,y in vertices};ys={y for x,y in vertices}
        rectangular=(not arcs and len(segments)==4 and len(xs)==len(ys)==2 and len(vertices)==4)
        _require(snap.profile.is_valid and snap.profile.area>0)
        bound=(min(x for x,y in extrema),min(y for x,y in extrema),max(x for x,y in extrema),max(y for x,y in extrema))
        tolerance=ARC_ERROR+1e-6 if arcs else 1e-6
        _require(all(abs(x-y)<tolerance for x,y in zip(bound,snap.profile.bounds)))
        return dict(bounds=bound,edges=len(segments),arcs=arcs,rectangular=rectangular,source=Path(layer.source).name)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,ArithmeticError):
        return None


def profile_result(proof):
    l,b,r,t=proof["bounds"]
    n=proof["edges"];arcs=proof["arcs"]
    return Result("规则判定符合", f"仅名义设计初筛：同版原生CAD外形与源Gerber Profile中心线逐一匹配{n}/{n}（直线{n-arcs}、圆弧{arcs}），Job明确该文件正极性；轮廓闭合无缝，非镀边设计。独立禁布区、外部产品装配图和实际加工公差仍需另审。",(l,b),f"{r-l:.6f} × {t-b:.6f} mm；闭合{n}/{n}","同版CAD外形与源Profile中心线一致、无虚拟微缝")


def _curve_hole_margin(polygon, hole):
    """Distance of a complete round/straight-slot bore to a verified contour."""
    from shapely.geometry import Point, LineString
    from .clearance import _axis
    _require(polygon.geom_type=="Polygon" and polygon.is_valid and not polygon.is_empty
             and polygon.area>0 and not len(polygon.interiors))
    _require(hole.shape in ("circle","slot") and 0<hole.minor<=hole.major
             and all(map(math.isfinite,(hole.x,hole.y,hole.minor,hole.major,hole.angle))))
    _require(hole.shape!="circle" or hole.major==hole.minor)
    axis = Point(hole.x,hole.y) if hole.major==hole.minor else LineString(_axis(hole))
    # A notch may cross the middle of a slot even if both endpoints lie inside.
    _require(polygon.covers(axis))
    return axis.distance(polygon.boundary)-hole.minor/2


def hole_boundary_result(board, inv, facts, evidence=None):
    """Zero-boundary geometric containment, no procurement/IPC clearance limit."""
    if not inv or facts is None:return None
    from shapely.errors import GEOSException
    try:
        from .dfm_focus import Snapshot
        from .dfm_design_via import prove_design_holes
        from .dfm_drill_report import review_drills
        from .dfm import collect
        snap=Snapshot(board)
        profile=prove_design_profile(snap,inv,evidence)
        if profile is None:return None
        holes=prove_design_holes(board,inv,facts,evidence or {})
        bores=collect(review_drills(board))
        _require(len(bores)==holes["total"]>0)
        l,b,r,t=profile["bounds"]
        measurements=[]
        for bore in bores:
            x,u,y,v=bore.bounds
            _require(all(math.isfinite(k) for k in (x,u,y,v)) and x<=u and y<=v)
            gap=min(x-l,r-u,y-b,t-v) if profile["rectangular"] else _curve_hole_margin(snap.profile,bore.hole)
            measurements.append((gap,bore))
        value,worst=min(measurements,key=lambda a:a[0])
        guard=holes["max_shift_mm"]+1e-6+(ARC_ERROR if profile["arcs"] else 0.)
        # For a curved/concave contour an uncertain or outside result remains open.
        if not profile["rectangular"] and value<=guard:return None
        if abs(value)<=guard:return None  # an edge touch is not a proven pass or violation
        return dict(status="规则判定符合" if value>guard else "规则判定不符合",gap=value,guard=guard,
                    point=worst.hole,layer=worst.layer,count=len(bores),rectangular=profile["rectangular"],
                    note=(f"仅名义设计几何：同版CAD、Gerber Job/真实Profile{profile['edges']}条线/弧及原生钻孔完整复核，{len(bores)}/{len(bores)} 孔。"
                          f"最小有向孔边余量 {value:.6f} mm，CAD源坐标及轮廓近似误差保护 {guard:.6f} mm。"
                          "0 mm仅为几何是否跨出板框的边界，不是采购孔边距或IPC数值；成品公差和特殊工艺另审。"))
    except (OSError,ValueError,TypeError,AttributeError,KeyError,ArithmeticError,GEOSException):
        return None
