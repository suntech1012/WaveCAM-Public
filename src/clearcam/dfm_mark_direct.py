"""Six independently visible fiducial checks, without certifying parent clauses."""
from collections import Counter,defaultdict
import math
from shapely import Point
from shapely.ops import unary_union
from shapely.errors import GEOSException
from .dfm_focus import Snapshot
from .dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN
from .dfm_legend_pad import _trust
from .dfm_pad_edge import boundary_kind
from .dfm_nominal import ARC_ERROR
from .copper import _shape
from .model import Flash

TITLES=(
    "4.3.4a · Mark存在性",
    "4.3.4a · 全局Mark数量（分面及范围）",
    "4.3.4b · 已明确Mark实心铜圆尺寸",
    "4.3.4b · 已明确Mark阻焊开窗尺寸",
    "4.3.4a · 已明确Mark中心到板边",
    "4.3.4a/b · 分布、防呆及局部例外",
)
def row(i,state,measured,detail):
    return DirectCheck(TITLES[i],state,measured,detail)
def unknown_all(reason):
    return [row(i,UNKNOWN,"—",reason) for i in range(6)]
def role(o):
    return str(o.aperture.pad_function).replace("_","").casefold()=="fiducialpad"
def coords(o):
    return o.center.x,o.center.y
def source_circle(g,o,p):
    return (isinstance(o,Flash) and coords(o)==p and o.polarity=="D"
            and o.aperture.is_round and not o.aperture.hole and not o.aperture.macro_geometry
            and not o.aperture.macro_name and not o.aperture.macro_parameters
            and 0<o.aperture.size_x<1000 and g.equals(_shape(o).surface()))
def limit(t,k):
    v=t.get(k);return float(v) if type(v) in (int,float) and math.isfinite(v) and v>0 else None
def ranges(values):
    return f"{min(values):.6f}–{max(values):.6f} mm" if values else "未测"
def mark_review(board,profile=None,evidence=None):
    if not getattr(board,"layers",None) or getattr(board,"preview_only_reason",None):
        return unknown_all("缺可评审制造图层")
    ev=evidence or {};t=(profile or {}).get("thresholds",{})
    if ev.get("stale") or ev.get("conflict"):return unknown_all("证据存在版本冲突或已失效")
    try:
        sn=Snapshot(board);known={};verified={};supplied={};complete_faces={}
        # A confirmed inventory can prove completeness only when tied to the
        # actual reported revision. No revision inferred from filenames.
        rev=(board.reported_job or {}).get("revision")
        v=ev.get("board_revision")
        full=bool(rev and v==rev and ev.get("coverage",{}).get("fiducials") is True
                  and ev.get("cad_workbook_revision",rev)==rev)
        if rev and (v and v!=rev or ev.get("cad_workbook_revision",rev)!=rev):
            return unknown_all("Mark资料版本与Job不一致")
        for side in ("top","bottom"):
            cu=sn.face(side,"线路")
            trusted=_trust(cu,side,"copper","positive")
            complete_faces[side]=trusted
            for o in cu.layer.flashes if cu.layer else []:
                if role(o):
                    if (side,coords(o)) in known:return unknown_all("存在重复明示Mark坐标")
                    known[side,coords(o)]="X2 FiducialPad"
        if full:
            for m in ev.get("fiducials",[]):
                side=m.get("side");p=tuple(m.get("xy",()))
                if side not in complete_faces or len(p)!=2 or not all(type(a) in (int,float) and math.isfinite(a) for a in p):
                    return unknown_all("Mark清单坐标或面别无效")
                k=(side,p)
                if k in supplied:return unknown_all("Mark清单重复")
                supplied[k]=m
                known.setdefault(k,"同版已确认Mark清单")
        ds=[];ws=[];edges=[];window_states=[];edge_states=[]
        dlim,wlim,elim=(limit(t,k) for k in ("fid_d","fid_window","fid_edge"))
        for (side,p),origin in known.items():
            cu,mask=sn.face(side,"线路"),sn.face(side,"阻焊")
            center=Point(*p)
            if not complete_faces[side]:continue
            hits=[(g,o) for g,o in cu.shapes if isinstance(o,Flash) and coords(o)==p and g.covers(center)]
            if len(hits)!=1:continue
            g,o=hits[0]
            # For manual identity, a contrary explicit aperture role blocks it.
            if o.aperture.pad_function and not role(o):continue
            if origin=="X2 FiducialPad" and not role(o):continue
            verified[side,p]=origin
            if source_circle(g,o,p):ds.append(o.aperture.size_x)
            if _trust(mask,side,"soldermask","negative"):
                # Use the entire connected opening (including unions), not just
                # a nominal aperture; exact isolated circular source is preferred.
                windows=[(h,a) for h,a in mask.shapes if h.covers(center)]
                if windows:
                    h,a=windows[0]
                    merged=unary_union([x for x,_ in mask.shapes])
                    containing=[x for x in ([merged] if merged.geom_type=="Polygon" else list(getattr(merged,"geoms",()))) if x.covers(center)]
                    if len(containing)==1:
                        region=containing[0]
                        exact=len(windows)==1 and source_circle(h,a,p) and region.equals(h)
                        value=a.aperture.size_x if exact else 2*center.distance(region.boundary)
                        ws.append(value)
                        guard=0. if exact else 2*mask.approximation_mm+1e-6
                        if wlim is not None:
                            window_states.append(PASS if value-guard>=wlim else FAIL if value+guard<wlim else UNKNOWN)
            _,strict=boundary_kind(sn)
            if strict and sn.profile is not None and sn.profile.covers(center):
                value=center.distance(sn.profile.boundary);edges.append(value)
                guard=ARC_ERROR if any(d.arc for l in board.layers if l.kind=="板框" for d in l.draws) else 1e-9
                if elim is not None:edge_states.append(PASS if value-guard>=elim else FAIL if value+guard<elim else UNKNOWN)
        n=len(known);ok=len(verified)
        if not n:
            return [row(0,UNKNOWN,"0 个明确Mark","普通Gerber的圆形焊盘可能是测试点；无明确属性不能判不存在。")]+[row(i,UNKNOWN,"—","需明确Mark身份或已确认清单后判断。") for i in range(1,6)]
        # Existence is an existential statement; a single source-proven Mark
        # suffices, not evidence of the required face or quantity.
        out=[row(0,PASS if ok else UNKNOWN,f"{ok}/{n} 个明确Mark已核实","只证明至少存在一个已确认的真实源铜焊盘；不代表数量与布局合规。")]
        counts=defaultdict(int)
        for k,m in supplied.items():
            if k in verified and m.get("scope") in ("global","single","panel"):
                counts[(k[0],m["scope"])]+=1
        lo,hi=limit(t,"fid_min"),limit(t,"fid_max")
        complete_inventory=bool(full and set(verified)==set(known)==set(supplied) and all(complete_faces.values())
                                and all(m.get("scope") in ("global","single","panel","local") for m in supplied.values()))
        count_text="；".join(f"{side}/{scope}={c}" for (side,scope),c in sorted(counts.items())) or f"明确Mark {ok} 个；全局/局部未分类"
        count_ok=bool(complete_inventory and counts and lo and hi and lo<=hi and all(lo<=c<=hi for c in counts.values()))
        # Even a complete declared inventory cannot establish the actual SMT
        # face or panel exceptions if the design does not declare that group.
        out.append(row(1,PASS if count_ok else UNKNOWN,count_text,
                       "仅核对已确认并声明范围的全局组数量；未证明每个生产面/拼板都需要或都有Mark。"))
        # Exact nominal diameter target, without invented acceptance tolerance.
        d_ok=bool(dlim is not None and n==ok==len(ds) and all(abs(d-dlim)<=1e-9 for d in ds))
        out.append(row(2,PASS if d_ok else UNKNOWN,f"{len(ds)}/{n}；{ranges(ds)}",
                       f"名义目标 {dlim:g} mm；未配置上下公差或特殊尺寸例外，不把偏离目标直接判废。" if dlim else "未配置本地批准的Mark名义尺寸"))
        def dimensional(i,values,states,lim,desc):
            fail=any(x==FAIL for x in states)
            allpass=n==ok==len(values)==len(states) and bool(states) and all(x==PASS for x in states)
            return row(i,FAIL if fail else PASS if allpass else UNKNOWN,f"{len(values)}/{n}；{ranges(values)}",
                (f"{desc}最低 {lim:g} mm；计入几何误差；只对已明确Mark，不认定实物质量。" if lim else "缺本地限值"))
        out.append(dimensional(3,ws,window_states,wlim,"完整同心有效开窗"))
        out.append(dimensional(4,edges,edge_states,elim,"可信闭合生产轮廓中心距"))
        out.append(row(5,UNKNOWN,f"{ok} 个已核实","对角/L型、方向防呆、局部细间距光学点及拼板/设备例外仍需确认。"))
        return out
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return unknown_all("Mark几何或证据不完整，未强制判定")
