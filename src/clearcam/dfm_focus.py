"""Deterministic, local-only focused manufacturing review. No LLM or inferred pass."""
from dataclasses import dataclass, field
from pathlib import Path
import json, math, sys
from collections import Counter
from shapely import Point as SP, Polygon, LineString, box, STRtree
from shapely.affinity import rotate, translate
from shapely.ops import unary_union
from shapely.errors import GEOSException
from .copper import _shape, _ordered
from .dfm_nominal import nominal_contours, _segments, serious_warnings
from .model import Draw, Flash, Region, arc_points

RISK="风险候选"
MEASURED="已实测·未闭环"
MISSING="待补资料"
OK="范围内未见异常"
NA="不适用"
ADVICE="布局建议"
HUMAN="需人工复核"
EPS=1e-6
SIDES={"top":"顶层","bottom":"底层"}

@dataclass
class Finding:
    key: int
    title: str
    status: str
    measurement: str
    limit: str
    detail: str
    missing: tuple = ()
    xy: tuple | None = None

def default_focus_profile():
    # External private profile; never bundle internal values into the EXE.
    if getattr(sys,"frozen",False):
        return Path(sys.executable).parent/"focus-rules.json"
    return Path(__file__).resolve().parents[2]/"local_rules"/"focus-rules.json"

def load_focus_profile(path):
    p=Path(path)
    if p.stat().st_size>250000: raise ValueError("重点清单过大")
    obj=json.loads(p.read_text(encoding="utf-8-sig"))
    if obj.get("schema")!=1 or [r.get("id") for r in obj.get("rules",[])]!=list(range(1,17)):
        raise ValueError("重点清单须为16项、schema=1")
    if any(not isinstance(r.get("title"),str) or not isinstance(r.get("content"),str) for r in obj["rules"]):
        raise ValueError("重点清单缺少名称或要求")
    t=obj["thresholds"]
    required={"fid_d","fid_window","fid_edge","fid_preferred","fid_min","fid_max","laser_size","smt_same","smt_height_factor",
              "connector_clear","varistor_clear","probe_low","probe_high","probe_height","probe_sensitive","probe_bga",
              "coat_clear","edge_normal","edge_sensitive","edge_bga","edge_test","wave_height","wave_low","wave_high",
              "wave_preferred","polarity_gap","silk_height","bridge_pitch","bridge_gap","thermal_length","thermal_width",
              "thermal_hole","thermal_hole_gap","round_pin","square_pin","rect_pin_small","rect_pin_large",
              "ring_small","ring_medium","ring_large","ring_d_small","ring_d_medium","pitch_standard","pitch_caps"}
    if set(t)!=required: raise ValueError("重点清单数值字段不匹配")
    def check(v):
        if isinstance(v,list): return len(v)>0 and all(check(x) for x in v)
        return type(v) in (int,float) and math.isfinite(v) and 0 < v < 1000
    if not all(check(v) for v in t.values()): raise ValueError("数值无效")
    return obj

def load_evidence(path):
    p=Path(path)
    if p.stat().st_size>2_000_000: raise ValueError("补充资料过大")
    data=json.loads(p.read_text(encoding="utf-8-sig"))
    if data.get("schema")!=1: raise ValueError("补充资料 schema 须为1")
    for key in ("components","assembly_scope","test_points","holes","laser_regions","coating","fiducials","silk_text","polarity_marks","smd_pads","electrical_terminals","electrical_pairs","cad_locating_holes","cad_smd_pads","cad_test_points","cad_hole_connections","cad_sot89_pads"):
        if key in data and (not isinstance(data[key],list) or len(data[key])>20000):
            raise ValueError(f"{key} 须为列表")
    for key in ("process","coverage"):
        if key in data and not isinstance(data[key],dict): raise ValueError(f"{key} 须为对象")
    from .dfm_ai_evidence import validated_bundles
    validated_bundles(data.get("ai_review_evidence",[]))
    return data

def positive(v):
    if type(v) not in (int,float) or not math.isfinite(v) or v<=0: raise ValueError("尺寸必须为正数")
    return float(v)

def xy(v):
    if not isinstance(v,(tuple,list)) or len(v)!=2 or any(type(a) not in (int,float) or not math.isfinite(a) for a in v):
        raise ValueError("坐标无效")
    return tuple(map(float,v))

def _poly(item):
    c=xy(item["xy"]); w,h=map(positive,item["size"])
    deg=item.get("rotation",0)
    if type(deg) not in (int,float) or not math.isfinite(deg): raise ValueError("旋转角无效")
    return translate(rotate(box(-w/2,-h/2,w/2,h/2),deg,origin=(0,0)),*c)

def _surface(obj):
    # One geometry implementation for all DFM paths; never bypass unsupported
    # or excessive-tolerance objects via a more permissive fallback.
    return _shape(obj).surface()

@dataclass
class Geometry:
    shapes: list=field(default_factory=list) # (geometry, original obj)
    complete: bool=False
    skipped: int=0
    layer: object=None
    approximation_mm: float=0.

class Snapshot:
    def __init__(self,board):
        self.board=board; self.cache={}
        self.outline_diagnostics={}
        self.outline=nominal_contours(board,diagnostics=self.outline_diagnostics)
        self.profile=None; self.boundary=None
        if self.outline:
            p=Polygon()
            for ring in self.outline[0]: p=p.symmetric_difference(Polygon(ring))
            if p.is_valid and not p.is_empty: self.profile=p; self.boundary=p.boundary
        if self.boundary is None:
            # Open or approximate profiles give positive risk clues only, never an acceptance result.
            layers=[l for l in board.layers if l.kind=="板框" and not l.negative and not serious_warnings(l)]
            if len(layers)==1:
                lines=[]
                for d in layers[0].draws:
                    try: points=_segments(d)
                    except (ValueError,ArithmeticError):
                        if d.arc and d.center:
                            points=[(p.x,p.y) for p in arc_points(d.start,d.end,d.center,d.clockwise)]
                        else: continue
                    if len(points)>1: lines.append(LineString(points))
                if lines: self.boundary=unary_union(lines)
    def layer(self,kind):
        if kind in self.cache:return self.cache[kind]
        ls=[l for l in self.board.layers if l.kind==kind]
        g=Geometry()
        if len(ls)!=1 or self.board.preview_only_reason:
            self.cache[kind]=g; return g
        l=ls[0];g.layer=l
        if l.negative or serious_warnings(l) or l.object_count>60000:
            self.cache[kind]=g;return g
        dark=[]; complete=True
        try:
            for obj in _ordered(l):
                try:
                    feature=_shape(obj)
                    shape=feature.surface()
                    if feature.approximate:g.approximation_mm=max(g.approximation_mm,.001)
                    if feature.radius:g.approximation_mm=max(g.approximation_mm,.0001)
                    if not shape.is_valid or shape.is_empty: raise ValueError("图形无效")
                except (ValueError,ArithmeticError,GEOSException):
                    g.skipped+=1;complete=False
                    if obj.polarity!="D":
                        # Unknown clear exposure can erase any candidate on this layer.
                        dark=[];break
                    continue
                if obj.polarity=="D":dark.append((shape,obj))
                elif obj.polarity=="C":
                    nxt=[]
                    for old,orig in dark:
                        rem=old.difference(shape) if old.intersects(shape) else old
                        if not rem.is_empty:nxt.append((rem,orig))
                    dark=nxt
                else: dark=[];complete=False;break
            g.shapes=dark;g.complete=complete
        except (ValueError,GEOSException,ArithmeticError):g.shapes=[];g.complete=False
        self.cache[kind]=g;return g
    def face(self,side,kind): return self.layer(SIDES[side]+kind)
    def holes(self):
        out=[]
        for l in self.board.layers:
            if l.kind!="钻孔" or l.negative or serious_warnings(l):continue
            for f in l.flashes:
                if f.polarity=="D" and f.aperture.is_round:
                    from .dfm_drill_report import plating
                    out.append((f.center.x,f.center.y,f.aperture.size_x,f.aperture.pad_function,plating(l,f)))
        return out
    def nearest_edge(self,geom):
        if self.boundary is None:return None
        d=geom.distance(self.boundary)
        if self.profile is not None and not self.profile.covers(geom):
            return -d if d>0 else 0.0
        return d

def _center(g):return (g.centroid.x,g.centroid.y)
def _same_center(g,p,tol=.03):return math.dist(_center(g),p)<=tol
def _pad_at(shapes,p):
    candidates=[(g,f) for g,f in shapes if isinstance(f,Flash) and g.covers(SP(*p))]
    if len(candidates)!=1:return None
    return candidates[0][0]
def _min_pairs(a,b=None):
    same=b is None
    if same:b=a
    if not a or not b or (same and len(a)<2):return None
    tree=STRtree([g for g,_ in b]);best=None
    # Exact distances to geometries. Limit pathological input.
    visits=0
    for i,(g,_) in enumerate(a):
        if same:
            seed=(i+1)%len(b)
        else: seed=int(tree.nearest(g))
        bound=g.distance(b[seed][0])
        if best: bound=min(bound,best[0])
        # Buffering a round polygon may undershoot its analytic bounding
        # rectangle (segment discretization). Expand the exact bounds rather
        # than the approximate buffer envelope: no nearest pair can be lost.
        x0,y0,x1,y1=g.bounds
        for j in tree.query(box(x0-bound-EPS,y0-bound-EPS,x1+bound+EPS,y1+bound+EPS)):
            j=int(j)
            if same and j<=i:continue
            visits+=1
            if visits>300000:raise ValueError("候选数量超限")
            d=g.distance(b[j][0])
            if best is None or d<best[0]:best=(d,_center(g),i,j)
            if d<=EPS:return best
    return best

def _pair_candidate(s, left, right, per_side=True):
    best=None
    for side in SIDES:
        a=left(side);b=right(side)
        result=_min_pairs(a,b)
        if result and (best is None or result[0]<best[0]):best=(*result,side)
    return best

def _coverage(data,key): return data.get("coverage",{}).get(key) is True
def _side_items(items,side):return [(v,_poly(v)) for v in items if v.get("side")==side]
def _hole_meta(holes,p):
    matches=[h for h in holes if math.dist(xy(h["xy"]),p)<=.025]
    return matches[0] if len(matches)==1 else None

def review_focus(board,profile,evidence=None,*,snapshot=None):
    ev=evidence or {}; t=profile["thresholds"]; rules=profile["rules"]
    snap=snapshot or Snapshot(board); holes=snap.holes(); result=[]
    bodies=ev.get("components",[])
    test=ev.get("test_points",[])
    hmeta=ev.get("holes",[])
    coat=ev.get("coating",[])
    process=ev.get("process",{})
    paste={side:snap.face(side,"钢网") for side in SIDES}
    cu={side:snap.face(side,"线路") for side in SIDES}
    mask={side:snap.face(side,"阻焊") for side in SIDES}
    silk={side:snap.face(side,"丝印") for side in SIDES}
    total_paste=sum(len(g.shapes) for g in paste.values())
    holes_by_side={}
    for side in SIDES:
        entries=[]
        flashes=[g for g,f in cu[side].shapes if isinstance(f,Flash)]
        if flashes:
            tree=STRtree(flashes)
            for x,y,d,role,plated in holes:
                hits=tree.query(SP(x,y),predicate="covered_by")
                if len(hits)==1:entries.append((flashes[int(hits[0])],(x,y,d,role,plated)))
        holes_by_side[side]=entries
    def emit(n,status,measurement,limit,detail,missing=(),point=None):
        rule=rules[n-1]
        result.append(Finding(n,rule["title"],status,str(measurement),str(limit),detail,tuple(dict.fromkeys(missing)),point))
    def mm(v):return "—" if v is None else f"{v:.3f} mm"
    def fact(n,fn):
        try:fn()
        except (ValueError,TypeError,KeyError,ArithmeticError,GEOSException) as exc:
            emit(n,MISSING,"—","见重点清单","数据缺失或无效，未作确认。",("对应资料/有效几何",))
    def pads(side):return paste[side].shapes
    def dip_candidates(side):return holes_by_side[side]
    def scope_missing():return () if ev.get("board_scope") in ("single","panel") else ("单板/拼板及工艺边声明",)

    def f1():
        from .dfm_mark import declared_marks
        marks=declared_marks(board,snap,ev)
        if marks:
            bad=[]; measured=[]
            for mark in marks:
                if mark.diameter is not None:measured.append(mark.diameter)
                if mark.opening is not None and mark.opening+EPS<t["fid_window"]:bad.append(mark.xy)
                if mark.edge is not None and mark.edge+EPS<t["fid_edge"]:bad.append(mark.xy)
            globals_by_side={side:sum(m.side==side and m.scope in ("single","panel","global") for m in marks) for side in SIDES}
            miss=scope_missing()+("实际光学点分布、防呆、双面/拼板关系及细间距局部基准",)
            if not all(m.complete for m in marks):miss+=("明确阻焊开窗及可信板框/圆盘完整性",)
            openings=[m.opening for m in marks if m.opening is not None];edges=[m.edge for m in marks if m.edge is not None]
            status=RISK if bad else MEASURED
            emit(1,status,f"明确Mark {len(marks)} 个；全局 TOP/BOTTOM {globals_by_side['top']}/{globals_by_side['bottom']}；最小窗 {mm(min(openings,default=None))}；最小边距 {mm(min(edges,default=None))}",
                 f"{t['fid_min']}–{t['fid_max']} 个；推荐圆 {t['fid_d']}；窗≥{t['fid_window']}、边距≥{t['fid_edge']} mm",
                 "按明确设计属性或用户核验的坐标寻找铜面、阻焊开窗轮廓及板边。推荐/局部例外和防呆仍需对应资料。",miss,bad[0] if bad else marks[0].xy)
            return
        candidates=[]
        # Match round copper and same-centred mask geometry; actual FID identity requires explicit marking.
        for side in SIDES:
            for g,o in cu[side].shapes:
                if not isinstance(o,Flash) or not o.aperture.is_round or abs(o.aperture.size_x-t["fid_d"])>.03:continue
                p=(o.center.x,o.center.y)
                wins=[(m,mo) for m,mo in mask[side].shapes if isinstance(mo,Flash) and _same_center(m,p)
                      and mo.aperture.is_round and abs(mo.aperture.size_x-t["fid_window"])<=.05]
                if wins and not any(math.dist(p,(x,y))<d/2+.05 for x,y,d,_,_ in holes):
                    if not any(g.intersects(pad) for pad,_ in pads(side)):candidates.append((side,p,snap.nearest_edge(SP(*p))))
        known=ev.get("fiducials",[])
        src=known or [{"side":side,"xy":p} for side,p,_ in candidates]
        margins=[(snap.nearest_edge(SP(*xy(v["xy"]))),xy(v["xy"])) for v in src]
        margins=[a for a in margins if a[0] is not None]
        near=min(margins,default=(None,None),key=lambda q:q[0])
        miss=scope_missing()+("光学点实际属性、分布/防呆和设备识别",)
        status=RISK if margins and near[0]+EPS<t["fid_edge"] else MEASURED if src else MISSING
        emit(1,status,f"候选 {len(candidates)} 个；最小边距 {mm(near[0])}",
             f"{t['fid_min']}–{t['fid_max']} 个；圆/窗 {t['fid_d']}/{t['fid_window']} mm；边距≥{t['fid_edge']} mm",
             "按同心铜圆、阻焊圆、排除钻孔/钢网识别候选；未把普通圆焊盘认定为光学点。",miss,near[1])
    def f2():
        regs=ev.get("laser_regions",[])
        if not regs:
            emit(2,MISSING,"未指定镭射框",f"{t['laser_size']}×{t['laser_size']} mm，无线路/过孔","实际镭射位置不能从普通Gerber猜测。",("镭射区坐标",)+scope_missing());return
        bad=[]; incomplete=False
        for v in regs:
            g=_poly(v);w,h=map(positive,v["size"])
            if min(w,h)+EPS<t["laser_size"]:bad.append((g,"尺寸不足"))
            if any(g.intersects(SP(x,y).buffer(d/2)) for x,y,d,*_ in holes):bad.append((g,"钻孔交叠"))
            for c in cu.values():
                if not c.complete:incomplete=True
                if any(g.intersects(f) for f,_ in c.shapes):bad.append((g,"铜区交叠"))
        miss=scope_missing()+ (("完整铜区/孔属性",) if incomplete else ())
        emit(2,RISK if bad else MEASURED if miss else OK,f"{len(regs)} 区；{len(bad)} 个冲突",f"≥{t['laser_size']}×{t['laser_size']} mm","；".join(k for _,k in bad) or "指定区域几何实测。",miss,_center(bad[0][0]) if bad else None)
    def f3():
        if not bodies:
            minimum=min((p[0] for side in SIDES if (p:=_min_pairs(pads(side))) is not None),default=None)
            emit(3,MEASURED if minimum is not None else MISSING,f"锡膏开口最小净距 {mm(minimum)}","本体同类/异类、最大高度差、连接器及大公差件按清单","锡膏开口净距不等于器件本体间距。",("坐标+封装外形、器件类型/高度",));return
        violations=[];best=None;unknown=False
        for side in SIDES:
            items=_side_items(bodies,side)
            if len(items)>20000:raise ValueError("器件数量超限")
            smt=[(g,v) for v,g in items if v.get("mount")=="SMT"]
            others=[(g,v) for v,g in items if v.get("mount")!="SMT"]
            for result in (_min_pairs(smt),_min_pairs(smt,others)):
                if result:best=result[0] if best is None else min(best,result[0])
            if not smt:continue
            height_values=[];families=set()
            for v,g in items:
                if not v.get("family") or v.get("family")=="other":unknown=True
                else:families.add(v["family"])
                if "height" in v:height_values.append(positive(v["height"]))
            # Generic mixed SMT/DIP clearance requires its own rule. Special
            # connector/varistor distances are checked here, not generic approval.
            if len({v.get("family") for _,v in smt})>1 and any("height" not in v for _,v in smt):unknown=True
            if others and any(v.get("family") not in ("connector","varistor") for _,v in others):
                unknown=True
            max_h=max(height_values,default=0)-min(height_values,default=0)
            search=max(t["smt_same"]+t["smt_height_factor"]*max_h,t["connector_clear"],t["varistor_clear"])
            tree=STRtree([g for _,g in items])
            visits=0
            for i,(a,g) in enumerate(items):
                if a.get("mount")!="SMT":continue
                for k in tree.query(g,predicate="dwithin",distance=search+EPS):
                    k=int(k)
                    if k==i:continue
                    b,h=items[k]
                    if b.get("mount")=="SMT" and k<i:continue
                    visits+=1
                    if visits>300000:raise ValueError("器件空间候选超限")
                    d=g.distance(h);lim=0
                    if b.get("mount")=="SMT":
                        if not a.get("family") or not b.get("family") or "other" in (a.get("family"),b.get("family")):
                            unknown=True
                        elif a["family"]==b["family"]:lim=t["smt_same"]
                        elif "height" in a and "height" in b:
                            lim=t["smt_same"]+t["smt_height_factor"]*abs(positive(a["height"])-positive(b["height"]))
                        else:unknown=True
                    if "connector" in (a.get("family"),b.get("family")):lim=max(lim,t["connector_clear"])
                    if "varistor" in (a.get("family"),b.get("family")):lim=max(lim,t["varistor_clear"])
                    if lim and d+EPS<lim:violations.append((d,lim,xy(a["xy"])))
        miss=() if _coverage(ev,"components") and not unknown else ("完整器件外形、高度及分类",)
        emit(3,RISK if violations else MEASURED if miss or best is None else OK,f"本体最小 {mm(best)}；{len(violations)} 对低于要求",
             f"同类≥{t['smt_same']} mm；异类按高度差；连接器/大公差件另查","按同面旋转本体外形求净距；连接器推荐距离仅作提示。",miss,violations[0][2] if violations else None)
    def f4():
        if not test or not bodies:
            emit(4,MISSING,f"已声明测试点 {len(test)}；本体 {len(bodies)}","探针避让按本体高度和应力类别","不能把未标属性的圆焊盘等同测试点。",("测试点坐标及直径、本体高度/外形/敏感类别",));return
        vals=[]; risks=[];unknown=False
        for v in test:
            if v.get("side") not in SIDES:unknown=True;continue
            p=xy(v["xy"]);g=SP(*p).buffer(positive(v["diameter"])/2,quad_segs=48)
            for c,h in _side_items(bodies,v.get("side")):
                if "height" not in c or not c.get("family"):unknown=True; continue
                lim=t["probe_low"] if positive(c["height"])<t["probe_height"] else t["probe_high"]
                if c["family"] in ("mlcc","glass_diode","crystal"):lim+=t["probe_sensitive"]
                if c["family"]=="bga":lim+=t["probe_bga"]
                d=g.distance(h);vals.append(d)
                if d+EPS<lim:risks.append(p)
        miss=() if _coverage(ev,"components") and _coverage(ev,"test_points") and not unknown else ("完整测试点/器件/高度",)
        emit(4,RISK if risks else MEASURED if miss or not vals else OK,f"最小 {mm(min(vals,default=None))}；{len(risks)} 对低于要求","按高度与敏感类别分档","按同面测试点圆到旋转本体最短净距。",miss,risks[0] if risks else None)
    def f5():
        if process.get("coating") is False:
            emit(5,NA,"已确认不涂覆","—","来自明确工艺声明。");return
        if not coat or not bodies:
            emit(5,MISSING,"未提供涂覆边界或器件外形",f"禁涂器件至涂覆区≥{t['coat_clear']} mm","不依据阻焊推断三防漆范围。",("涂覆区域、禁涂器件、外形",));return
        vals=[]; risks=[]
        for v in coat:
            g=Polygon([xy(p) for p in v["polygon"]])
            if not g.is_valid:raise ValueError()
            for c,h in _side_items(bodies,v.get("side")):
                if c.get("no_coat") is not True:continue
                d=g.distance(h);vals.append(d)
                if d+EPS<t["coat_clear"]:risks.append(xy(c["xy"]))
        miss=() if _coverage(ev,"components") and _coverage(ev,"coating") and all(type(c.get("no_coat")) is bool for c in bodies) else ("完整涂覆/禁涂范围",)
        emit(5,RISK if risks else MEASURED if miss or not vals else OK,f"最小 {mm(min(vals,default=None))}；{len(risks)} 个冲突",f"≥{t['coat_clear']} mm","同面规划边界与禁涂器件本体距离。",miss,risks[0] if risks else None)
    def f6():
        matches=[];confirmed=[]
        for side in SIDES:
            frames=[g for g,_ in pads(side)]
            if not frames:continue
            tree=STRtree(frames)
            for x,y,d,role,plated in holes:
                hole=SP(x,y).buffer(d/2,quad_segs=48)
                if len(tree.query(hole,predicate="intersects")):
                    matches.append((x,y));m=_hole_meta(hmeta,(x,y))
                    if m and m.get("role")=="via" and m.get("plugged") is False and m.get("thermal_pad") is False:confirmed.append((x,y))
        complete=bool(holes) and total_paste>0 and all(g.complete for g in paste.values())
        miss=() if complete and _coverage(ev,"holes") and _coverage(ev,"smd_pads") else ("SMD焊盘完整映射、过孔角色/塞孔/散热属性",)
        from .dfm_pasted_pad import inspect as inspect_pasted
        whole=inspect_pasted(snap)
        measurement=f"锡膏开口与钻孔交叠 {len(matches)} 处；已知未塞非散热过孔 {len(confirmed)}"
        detail="有交叠不是自动确认为Via in Pad；无交叠仅覆盖锡膏开口。"
        if whole.status in ("pass","fail"):
            measurement+=f"；{whole.count}个完整CAD焊盘最小孔边距 {whole.lowest:.6f} mm"
            detail+=" 同包CAD完整焊盘与全部已载入通孔逐对检查；"+whole.reason
        if whole.status!="pass":miss+=("有锡膏完整CAD焊盘与通孔几何覆盖/分离",)
        emit(6,RISK if matches or whole.status=="fail" else MEASURED if miss else OK,measurement,"普通SMD焊盘禁未塞过孔",detail,miss,(confirmed or matches or [whole.xy])[0])
    def f7():
        if snap.boundary is None:
            emit(7,MISSING,"无可信边界","按普通/应力敏感/BGA/测试点分档","缺板框。",("明确闭合板框",));return
        vals=[(snap.nearest_edge(g),_center(g)) for side in SIDES for g,_ in pads(side)]
        risk=[]; allvals=[];edge_unknown=False
        edge_error=.005+(snap.outline[2][1] if snap.outline else 0.)
        for v in bodies:
            g=_poly(v);d=snap.nearest_edge(g)
            lim=t["edge_bga"] if v.get("family")=="bga" else t["edge_sensitive"] if v.get("family") in ("mlcc","glass_diode","crystal") else t["edge_normal"]
            allvals.append((d,xy(v["xy"])))
            if abs(d-lim)<=edge_error:edge_unknown=True
            if d+EPS<lim:risk.append(xy(v["xy"]))
        for v in test:
            g=SP(*xy(v["xy"])).buffer(positive(v["diameter"])/2)
            d=snap.nearest_edge(g);allvals.append((d,xy(v["xy"])))
            if abs(d-t["edge_test"])<=edge_error:edge_unknown=True
            if d+EPS<t["edge_test"]:risk.append(xy(v["xy"]))
        pick=min(allvals or vals,default=(None,None),key=lambda a:a[0])
        miss=() if snap.profile is not None and snap.outline and snap.outline[2][0]==0 and _coverage(ev,"components") and _coverage(ev,"test_points") and not edge_unknown and ev.get("board_scope") in ("single","panel") else ("可信板框/分板方式、器件外形和测试点；临界距离需确认",)
        status=RISK if risk or (pick[0] is not None and pick[0]+EPS<t["edge_normal"]) else OK if not miss and allvals else MEASURED if pick[0] is not None else MISSING
        emit(7,status,("本体/测试点" if allvals else "锡膏开口候选")+f" 最小 {mm(pick[0])}；确认本体/测试点异常 {len(risk)}",
             f"普通≥{t['edge_normal']}；敏感建议≥{t['edge_sensitive']}；BGA≥{t['edge_bga']}；测试点≥{t['edge_test']} mm",
             "按边界最短距离初筛；开口不能代替真实本体，未判断应力隔离例外。",miss,pick[1])
    def f8():
        if process.get("wave") is False:
            emit(8,NA,"明确不采用波峰焊","—","来自工艺声明。");return
        best=None; findings=[]; checked=0; unknown=0
        for side in SIDES:
            if process.get("wave_side") in SIDES and process["wave_side"]!=side:continue
            a=[(g,v) for v,g in _side_items(bodies,side) if v.get("mount")=="SMT"]
            if not a:a=pads(side)
            b=dip_candidates(side)
            q=_min_pairs(a,b)
            if q and (best is None or q[0]<best[0]):best=(*q,side)
            # Confirmed DIP pad identities + actual SMT body and height permit
            # rule-specific minima; retain the candidate for unclassified data.
            declared=[(g,meta) for g,(x,y,d,*_) in b if (meta:=_hole_meta(hmeta,(x,y))) and meta.get("role")=="dip"]
            if not declared:continue
            tree=STRtree([g for g,_ in declared])
            for v,g in _side_items(bodies,side):
                if v.get("mount")!="SMT":continue
                if "height" not in v:unknown+=1;continue
                lim=t["wave_low"] if positive(v["height"])<=t["wave_height"] else t["wave_high"]
                distance=g.distance(declared[int(tree.nearest(g))][0]);checked+=1
                if distance+EPS<lim:findings.append((distance,lim,xy(v["xy"])))
            for v in test:
                if v.get("side")!=side:continue
                g=SP(*xy(v["xy"])).buffer(positive(v["diameter"])/2)
                distance=g.distance(declared[int(tree.nearest(g))][0]);checked+=1
                if distance+EPS<t["wave_low"]:findings.append((distance,t["wave_low"],xy(v["xy"])))
        complete=process.get("wave") is True and process.get("wave_side") in SIDES and all(_coverage(ev,k) for k in ("holes","components","test_points","wave_robbers")) and not unknown and checked>0
        miss=() if complete else ("波峰焊面、DIP与拖锡焊盘属性、SMT高度/本体",)
        risk=bool(findings) or (not complete and best and best[0]+EPS<t["wave_low"])
        emit(8,RISK if risk else OK if complete else MEASURED if best else MISSING,
             f"最小几何候选 {mm(best[0] if best else None)}；已核实 {checked} 对；低于分档要求 {len(findings)}",
             f"≤{t['wave_height']} mm高/测试点：≥{t['wave_low']} mm；高件≥{t['wave_high']} mm",
             "优先使用已确认DIP铜焊盘与SMT本体/测试点；其他仅为锡膏、钻孔候选。拖锡焊盘覆盖须单独确认。",
             miss,findings[0][2] if findings else best[1] if best else None)
    def f9():
        marks=ev.get("polarity_marks",[])
        if not marks:
            emit(9,MISSING,"未取得位号到极性标记的映射",f"标记隔离≥{t['polarity_gap']} mm、装配不遮挡","不把任意丝印线推断为正负极。",("极性器件清单、标记坐标/形状、装配外形",));return
        vals=[];risks=[]
        for v in marks:
            g=_poly(v);side=v.get("side")
            if side not in SIDES:raise ValueError()
            other=[h for h,_ in silk[side].shapes if not g.covers(h)]
            d=min((g.distance(h) for h in other),default=None)
            if d is not None:
                vals.append(d)
                if d+EPS<t["polarity_gap"]:risks.append(xy(v["xy"]))
            if any(g.intersects(h) for _,h in _side_items(bodies,side)):risks.append(xy(v["xy"]))
        emit(9,RISK if risks else HUMAN,f"标记 {len(marks)}；最小 {mm(min(vals,default=None))}",f"≥{t['polarity_gap']} mm","标记几何已筛；极性符号正误、清晰性仍需核对图纸。",("完整极性清单/标识图",) if not _coverage(ev,"polarity") else (),risks[0] if risks else None)
    def f10():
        overlaps=0;where=None;edgehits=0; minedge=None
        for side in SIDES:
            if not pads(side):continue
            frames=[g for g,_ in pads(side)]
            tree=STRtree(frames)
            for g,_ in silk[side].shapes:
                if any(g.intersects(frames[int(j)]) for j in tree.query(g)):
                    overlaps+=1
                    if where is None:where=_center(g)
                d=snap.nearest_edge(g)
                if d is not None:
                    minedge=d if minedge is None else min(minedge,d)
                    if d<=EPS:edgehits+=1
        text=ev.get("silk_text",[])
        heights=[positive(v["height"]) for v in text if "height" in v]
        low=sum(v+EPS<t["silk_height"] for v in heights)
        miss=("完整丝印文字语义/字高和焊盘开窗属性",)
        emit(10,RISK if overlaps or edgehits or low else MEASURED if any(g.shapes for g in silk.values()) else MISSING,
             f"丝印/锡膏交叠 {overlaps} 个；触边 {edgehits}；最小边距 {mm(minedge)}；已知小字 {low}",
             f"字高≥{t['silk_height']} mm；不压焊盘/板边/其他丝印",
             "按可解析的露铜候选(锡膏)与丝印图形相交、边界相交筛查，不把字形笔画高度冒充字高。",miss,where)
    def pin_limit(meta):
        p=meta.get("pin",{});kind=p.get("shape")
        if kind=="round":
            d=positive(p["d"]);a=next((r for r in t["round_pin"] if d<=r[0]),None)
            return ("circle",d+a[1],d+a[2]) if a else None
        if kind in ("square","rect"):
            a,b=map(positive,p["size"]);a,b=max(a,b),min(a,b)
            if kind=="square" or a/b<=1.5:
                low,high=t["square_pin"];x=math.hypot(a,b);return "circle",x+low,x+high
        return None
    def f11():
        from .measure import board_holes
        from .model import Board
        trustworthy=Board(layers=[l for l in board.layers if l.kind=="钻孔" and not serious_warnings(l)])
        bores=list(board_holes(trustworthy)); vals=[h.minor for h in bores];bad=[];tested=0;unknown=0
        found=set()
        for h in bores:
            matches=[(i,m) for i,m in enumerate(hmeta) if math.dist(xy(m["xy"]),(h.x,h.y))<=.025]
            if len(matches)!=1:
                unknown+=1;continue
            i,m=matches[0]
            if i in found:
                unknown+=1;continue
            found.add(i)
            if m.get("role") in ("via","npth"):continue
            if m.get("role")!="dip" or not m.get("ref"):
                unknown+=1;continue
            pin=m.get("pin",{});kind=pin.get("shape")
            fd=m.get("finished_size")
            if not isinstance(fd,list) or len(fd)!=2:
                unknown+=1;continue
            actual=tuple(sorted(map(positive,fd),reverse=True))
            lim=pin_limit(m);valid=None
            if lim is not None and h.shape=="circle" and abs(actual[0]-actual[1])<=EPS:
                valid=lim[1]-EPS<=actual[1]<=lim[2]+EPS
            elif kind=="rect" and h.shape=="slot":
                a,b=sorted(map(positive,pin["size"]),reverse=True)
                if a/b>1.5 and isinstance(pin.get("angle_deg"),(int,float)) and type(pin["angle_deg"]) is not bool:
                    theta=math.radians(float(pin["angle_deg"]))-h.angle
                    if not math.isfinite(theta):raise ValueError("引脚方向无效")
                    c0,s0=math.cos(theta),math.sin(theta)
                    span=max(0.,(actual[0]-actual[1])/2);radius=actual[1]/2
                    fits=all(math.hypot(max(abs(c0*u-s0*v)-span,0),s0*u+c0*v)<=radius+EPS
                             for u in (-a/2,a/2) for v in (-b/2,b/2))
                    if not fits:valid=False
                    elif abs(math.sin(theta))<=1e-6:
                        lower,upper=t["rect_pin_small"] if a<=1 else t["rect_pin_large"]
                        valid=all(lower-EPS<=z-v<=upper+EPS for z,v in zip(actual,(a,b)))
                    # No configured angular tolerance: only aligned nominal
                    # axes can satisfy this nominal table rule.
            if valid is None:unknown+=1;continue
            tested+=1
            if not valid:bad.append((h.x,h.y))
        dr=[l for l in board.layers if l.kind=="钻孔"]
        all_drills=bool(dr and all(not l.negative and not serious_warnings(l) for l in dr)
                         and len(bores)==sum(len(l.flashes)+len(l.draws) for l in dr))
        if any(i not in found for i,m in enumerate(hmeta) if m.get("role")=="dip"):unknown+=1
        miss=() if all_drills and _coverage(ev,"holes") and _coverage(ev,"finished_holes") and unknown==0 and tested>0 else ("完整DIP引脚尺寸/形状、方向、成品孔径及孔角色",)
        emit(11,RISK if bad else OK if tested and not miss else MEASURED if vals else MISSING,
             f"圆/槽孔 {len(vals)}；短轴 {mm(min(vals,default=None))}–{mm(max(vals,default=None))}；匹配 {tested}；超出 {len(bad)}",
             "按引脚尺寸、可接受孔径表（圆/方/矩形/槽孔）","名义尺寸与明确成品孔分开；长宽比>3:2矩形需核对槽孔两轴、板坐标方向和矩形角点包络。",
             miss,bad[0] if bad else None)
    def f12():
        vals=[];risks=[];known=0
        for side in SIDES:
            for g,(x,y,d,*_) in dip_candidates(side):
                if not g.covers(SP(x,y)):continue
                shell=g.boundary.distance(SP(x,y))*2
                vals.append(shell)
                cap=t["ring_small"] if d<=t["ring_d_small"] else t["ring_medium"] if d<=t["ring_d_medium"] else t["ring_large"]
                m=_hole_meta(hmeta,(x,y))
                if m and m.get("role")=="dip":known+=1
                if shell+EPS<d+cap:risks.append((x,y))
        emit(12,RISK if risks else MEASURED if vals else MISSING,f"候选环盘 {len(vals)}；最小内切盘径 {mm(min(vals,default=None))}；低于常规候选 {len(risks)}",
             "按孔径分档最小D1；削铜椭圆补偿另判","以孔中心到焊盘边界的最短半径×2，不判定削盘例外、实际孔镀性或成品孔环。",
             ("确认DIP身份、成品孔/削盘补偿",),risks[0] if risks else None)
    def f13():
        vals=[]; hits=[]
        for side in SIDES:
            entries=dip_candidates(side)
            if not entries:continue
            tree=STRtree([SP(x,y) for _,(x,y,*_) in entries])
            visits=0
            for i,(a,(x,y,d,*_)) in enumerate(entries):
                for j in tree.query(SP(x,y),predicate="dwithin",distance=t["bridge_pitch"]+EPS):
                    j=int(j)
                    if j<=i:continue
                    visits+=1
                    if visits>300000:raise ValueError("钻孔候选过密")
                    b,(u,v,e,*_)=entries[j]
                    gap=a.distance(b);vals.append(gap)
                    if gap+EPS<t["bridge_gap"]:hits.append((x,y))
        emit(13,RISK if hits else MEASURED if vals else MISSING,f"小节距钻孔焊盘对 {len(vals)}；最小净距 {mm(min(vals,default=None))}；间距候选 {len(hits)}",
             f"pitch≤{t['bridge_pitch']} mm时，削/偏焊盘目标≥{t['bridge_gap']} mm",
             "几何候选；隔断丝印、盗锡焊盘或治具拖锡是可选的不同补偿措施，不能据间距单独判废。",
             ("DIP身份、波峰进板方向、盗锡/治具确认",),hits[0] if hits else None)
    def f14():
        hits=[]
        for side in SIDES:
            regions=[g for g,obj in cu[side].shapes if isinstance(obj,Region)]
            if not regions:continue
            tree=STRtree(regions)
            for g,(x,y,d,*_) in dip_candidates(side):
                for j in tree.query(g,predicate="covered_by"):
                    if regions[int(j)].area>g.area*4:
                        hits.append((x,y));break
        emit(14,RISK if hits else MEASURED if any(c.shapes for c in cu.values()) else MISSING,
             f"大面积铜覆盖钻孔焊盘候选 {len(hits)}",
             f"连接筋长≥{t['thermal_length']} mm、宽≤{t['thermal_width']} mm；聚热孔另查",
             "以大铜区域覆盖焊盘定位直连候选，四倍面积仅为搜索启发式，不是合格阈值；未证明网络/热设计。",
             ("DIP识别、网表、花焊盘/聚热孔用途",),hits[0] if hits else None)
    def f15():
        near=[]
        points=[SP(x,y) for x,y,*_ in holes]
        if len(points)>1:
            from collections import Counter
            multiplicity=Counter((x,y) for x,y,*_ in holes)
            tree=STRtree(points)
            if any(n>1 for n in multiplicity.values()):near.append(0.)
            for p in points:
                if multiplicity[(p.x,p.y)]>1:continue
                _,dist=tree.query_nearest(p,exclusive=True,all_matches=False,return_distance=True)
                if len(dist):near.append(float(dist[0]))
        candidates=sorted(set(round(x,2) for x in near))
        groups={}
        for x,y,d,*_ in holes:
            m=_hole_meta(hmeta,(x,y))
            if m and m.get("role")=="dip" and m.get("ref"):
                groups.setdefault(m["ref"],[]).append((x,y,m))
        checked=0;bad=[];actual=[];unknown=0
        for ref,points in groups.items():
            if len(points)!=2:unknown+=1;continue
            a,b=points;pitch=math.dist(a[:2],b[:2]);meta=a[2]
            expect=meta.get("expected_pitch")
            if expect is None and meta.get("family")=="electrolytic" and "body_diameter" in meta:
                dm=positive(meta["body_diameter"])
                expect=next((p for d,p in t["pitch_caps"] if abs(d-dm)<.001),None)
            if expect is None or "pitch_tolerance" not in meta:unknown+=1;continue
            expect=positive(expect);tol=positive(meta["pitch_tolerance"]);checked+=1;actual.append(pitch)
            if abs(pitch-expect)>tol+EPS:bad.append(a[:2])
        miss=() if _coverage(ev,"component_pinmap") and checked and not unknown else ("BOM型号、器件引脚对应关系和规格书公差",)
        emit(15,RISK if bad else OK if not miss else MEASURED if candidates else MISSING,
             f"已匹配 {checked}；异常 {len(bad)}；最近孔距候选："+", ".join(map(str,candidates[:12]))+" mm",
             "标准器件pitch及电解电容外径对照（需实际公差）",
             "按明确同一两引脚器件的孔中心距与规格比对；未映射机械孔距仅作为线索。",miss,bad[0] if bad else None)
    def f16():
        counts=[len(pads(side)) for side in SIDES];n=len(holes)
        if not any(counts) and not n:
            emit(16,MISSING,"无可识别图元","布局建议","未加载足够设计图层。",("有效Gerber",));return
        hint="双面有锡膏开口，可优先评估低开口数侧的器件迁移；不直接改变电路。" if all(counts) else "仅检测到一侧锡膏开口；不能单凭开口断定安装方式。"
        emit(16,ADVICE,f"TOP/BOTTOM 锡膏图元 {counts[0]}/{counts[1]}；名义圆孔 {n}","单面贴装/减少混装为改善方向",hint+" DIP替代需研发及供应链确认。")
    for n,fn in enumerate((f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13,f14,f15,f16),1):fact(n,fn)
    assert len(result)==16
    return result
