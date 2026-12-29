"""""Exact positive aperture primitive-to-via nominal separation.

Composite macro distance is the minimum over exact positive primitives,
not a tessellated union. Full source flash shapes overbound remaining copper.
Never infer solder fill/plugging or ground role from geometry.
""""" 
from math import isfinite
from collections import Counter
from shapely.errors import GEOSException
from .copper import _shape,_placement,_polygon,Feature,XY
from .dfm_pasted_pad import _exact,_gap,GUARD
from .dfm_native_smd import inspect_native_smd
from .dfm_native_npth import native_npth_result
from .dfm_drill_report import review_drill_geometry,review_copper,plating
from .dfm_npth_source import _source_role
from .dfm_company import Result,CANDIDATE
from .model import Flash

PAD_ROLES={'SMDPAD','BGAPAD','HEATSINKPAD','TESTPAD','COMPONENTPAD','CONNECTORPAD','CASTELLATEDPAD','FIDUCIALPAD','WASHERPAD'}
SMD_ROLES={'SMDPAD','BGAPAD','HEATSINKPAD','TESTPAD'}
BUDGET=400000

def role(f):
    return str(f.aperture.pad_function).replace('_','').upper()

def parts(f):
    ap=f.aperture
    if not isinstance(f,Flash) or f.polarity!='D':raise ValueError('not a positive flash')
    if not ap.macro_geometry:return [_exact(f)]
    # _shape validates parsed macro support and positive primitive union.
    # Use exact individual components for distance; no buffered polygon distance.
    _shape(f)
    out=[]
    for kind,*args,rotation in ap.macro_geometry:
        place=_placement(f.center,rotation+ap.rotation)
        if kind=='C':
            d,u,v=args
            if not isfinite(d) or d<=0:raise ValueError('invalid macro circle')
            out.append(Feature(XY(place(u,v)),d/2,f.center))
        elif kind=='R':
            w,h,u,v=args
            out.append(Feature(_polygon([place(u+i*w/2,v+j*h/2) for i,j in ((1,1),(-1,1),(-1,-1),(1,-1))]),0.,f.center))
        elif kind=='P':
            raw,=args
            if not raw or raw[0]!=raw[-1]:raise ValueError('unclosed macro outline')
            out.append(Feature(_polygon([place(u,v) for u,v in raw[:-1]]),0.,f.center))
        else:raise ValueError('unsupported macro primitive')
    if not out or len(out)>24 or any(x.core.is_empty or not x.core.is_valid for x in out):raise ValueError('incomplete macro')
    return out

def inspect(snapshot,inv):
    if not inv:return None
    b=snapshot.board
    try:
        s=inspect_native_smd(snapshot,inv)
        # Retain strict product/CAD binding and closed CAD/drill scope.
        np=native_npth_result(b,inv.get('npth_inventory'))
        if not s or s['status']!='规则判定符合' or not np or np.status not in ('规则判定符合','条件不适用'):
            return None
        n=len(review_copper(b));vias=[];all_holes=[]
        checked=0
        for l in review_drill_geometry(b):
            for o in l.flashes+l.draws:
                if not _source_role(l,o,n):return None
                x=_exact(o);all_holes.append(x)
                if plating(l,o) is False:continue
                k=l.native_drill_function.get(o.aperture.code)
                if k=='via' and isinstance(o,Flash):vias.append(x)
                elif k!='component':return None
        if len(all_holes)!=sum(l.object_count for l in b.layers if l.kind=='钻孔') or not all_holes or not vias:return None
        rows=[]
        for side in ('top','bottom'):
            face=snapshot.face(side,'线路')
            if not face.complete or not face.layer:return None
            for f in face.layer.flashes:
                r=role(f)
                if r=='VIAPAD':continue
                if r not in PAD_ROLES or f.polarity!='D':return None
                fs=parts(f);checked+=len(fs)*(len(vias)+len(all_holes))
                if checked>BUDGET:return None
                dv=min(_gap(x,h) for x in fs for h in vias)
                dh=min(_gap(x,h) for x in fs for h in all_holes)
                rows.append(dict(side=side,ref=f.component_ref,pin=f.pin_number,role=r,xy=[f.center.x,f.center.y],
                    source_nets=list(f.net_names),via_gap_mm=dv,all_hole_gap_mm=dh))
        smd=[x for x in rows if x['role'] in SMD_ROLES]
        if not smd or len(smd)!=s['total']:return None
        from .dfm_cad_pad_envelope import prove_all_pads
        proof=prove_all_pads(b,inv,vias) if all(x["via_gap_mm"]>GUARD for x in rows) else None
        return dict(all_pad_proof=proof,rows=rows,pads=len(rows),smd=len(smd),vias=len(vias),holes=len(all_holes),
                    min_smd_hole=min(x['all_hole_gap_mm'] for x in smd),
                    min_via=min(rows,key=lambda x:x['via_gap_mm']),
                    hits=[x for x in rows if x['via_gap_mm']<=GUARD])
    except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return None

def result(snapshot,inv):
    a=inspect(snapshot,inv)
    if not a:return None
    hits=a['hits']
    details='、'.join(f"{x['ref'] or '?'}:{x['pin'] or '?'} ({','.join(x['source_nets']) or '未知网络'})" for x in hits[:12])
    note=(f"完整同版CAD与源铜SMD焊盘 {a['smd']} 个；所有明确非ViaPad铜源闪光 {a['pads']} 个；明确ViaDrill {a['vias']} 个 / 全部通孔 {a['holes']}。"
        f"解析正宏源焊盘全部圆/矩形/多边形组件，不以离散近似稿作净距。SMT完整源焊盘最小至全部孔净距 {a['min_smd_hole']:.6f}mm；"
        f"所有非ViaPad源焊盘潜在过孔交叠或临界 {len(hits)} 处。")
    p=a.get("all_pad_proof")
    if p and not hits:
        note+=f"同版CAD全部元件焊盘外层身份 {p['pads']} 个和合法Gerber源闪光逐一一致，原生Via孔 {p['via_count']} 个全匹配；完整CAD保守包络与过孔的最小净距 {p['cad_gap']:.6f} mm（保护 {p['guard']:.3f} mm），源非ViaPad图元亦无交叠。全部元件焊盘皆无Via覆盖，故不依赖接地或塞孔状态。仅判名义设计，不是实物验收。"
        return Result("规则判定符合",note,tuple(a["min_via"]["xy"]),f"{a['min_via']['via_gap_mm']:.6f} mm","非接地焊盘内禁止未塞过孔")
    if hits:note+='位号/引脚：'+details+'。非接地网络分类、塞孔工艺及最终剩余铜仍需确认，不直接判废。'
    else:note+='该范围名义源图元未交叠；仍需确保所有非闪光设计焊盘的范围完整，不能以部分范围判通过。'
    return Result(CANDIDATE if hits else '已实测·待补证据',note,tuple(a['min_via']['xy']),
                  f"SMT至孔 {a['min_smd_hole']:.6f} mm；源交叠/临界 {len(hits)}",
                  "非接地焊盘内禁止未塞过孔")
