"""""Proof that every native design NPTH round hole is present in the source drill layer.

Checking all NPTH is a conservative superset of footprint locating holes.
No physical plating/finished hole or actual mounting-purpose inference.
""""" 
from math import dist,isfinite
from .dfm_company import Result
from .dfm_mask_bridge import fingerprint
from .dfm_drill_report import review_drill_geometry,review_copper,plating,straight_slots
from .dfm_npth_source import _source_role,_copper_scope
from .dfm_nominal import serious_warnings
from .dfm import circles
from .model import Flash
from shapely import Point,LineString

TOL=.002

def inventory(board,cad,origin,enabled,*,cad_path=None,cad_sha=None):
    from .dfm_kicad_cad import _global
    if not enabled or not cad_path or not cad_sha:return None
    key=fingerprint(board)
    if not key:return None
    items=[];valid=not(cad['issues'] or cad['duplicate_refs'])
    for c in cad['footprints']:
        for p in c['pads']:
            if p.get('kind') not in ('smd','thru_hole','np_thru_hole','connect'):
                valid=False
            if p.get('kind')!='np_thru_hole':continue
            dia=p.get('round_drill_mm')
            if (p.get('no_net') is not True or type(dia) not in (int,float) or
                    not isfinite(dia) or dia<=0 or p.get('drill_present') is not True):
                valid=False;continue
            items.append((c['ref'],_global(c,p,origin),dia))
    return dict(board_key=key,cad_file=str(cad_path),cad_sha=cad_sha,complete=valid,holes=tuple(items))

def native_npth_result(board,inv):
    if not inv:return None
    import hashlib
    from pathlib import Path
    try:
        key=fingerprint(board)
        path=Path(inv['cad_file'])
        if not key or key!=inv['board_key'] or path.stat().st_size>12*1024*1024 or hashlib.sha256(path.read_bytes()).hexdigest()!=inv['cad_sha']:
            return Result('待补证据','原生CAD或当前制造数据已变更，须重新核对。')
        holes=inv['holes'];complete=inv['complete'] is True
        n=len(review_copper(board));complete=complete and _copper_scope(review_copper(board))
        source=[];all_round=[];pth_axes=[];has_drill=False;unknown=0
        for layer in review_drill_geometry(board):
            if layer.kind!='钻孔':continue
            if layer.negative or serious_warnings(layer) or layer.regions or layer.file_polarity not in ('','positive'):
                unknown+=max(1,layer.object_count);continue
            round_ok=bool(circles(layer));slot_ok=bool(straight_slots(layer))
            for o in layer.flashes+layer.draws:
                has_drill=True
                v=plating(layer,o);dia=o.aperture.size_x
                if type(v) is not bool or not isfinite(dia) or dia<=0 or o.polarity!='D' or not _source_role(layer,o,n):
                    unknown+=1;continue
                if isinstance(o,Flash) and round_ok:
                    pos=(o.center.x,o.center.y)
                    all_round.append((v,pos,dia))
                    if v is False:source.append((pos,dia))
                    else:pth_axes.append((Point(*pos),dia/2))
                elif not isinstance(o,Flash) and slot_ok and v is True:
                    # Plated slots cannot overlap the matched NPTH circle.
                    pth_axes.append((LineString([(o.start.x,o.start.y),(o.end.x,o.end.y)]),dia/2))
                else:unknown+=1
        if len(holes)*max(1,len(all_round)+len(pth_axes)+len(source))>1000000:return Result('待补证据','全孔匹配超出安全计算规模。')
        used=set();matched=0;ambig=0;first=None
        for ref,pos,dia in holes:
            candidates=[(j,q,d) for j,(q,d) in enumerate(source) if dist(pos,q)<=TOL and abs(dia-d)<=TOL]
            other=[1 for v,q,d in all_round if v is True and dist(pos,q)<=TOL]
            if len(candidates)!=1 or candidates[0][0] in used or other:
                ambig+=1;continue
            j,q,d=candidates[0]
            if (any(i!=j and dist(q,qq)<= (d+dd)/2+TOL for i,(qq,dd) in enumerate(source))
                    or any(axis.distance(Point(*q))<=d/2+r+TOL for axis,r in pth_axes)):
                ambig+=1;continue
            used.add(j);matched+=1;first=first or q
        full=bool(complete and has_drill and not unknown and not ambig and matched==len(holes)==len(source))
        if full:status='规则判定符合' if holes else '条件不适用'
        elif matched:status='已实测·待补证据'
        else:status='待补证据'
        return Result(status,f'同版原生CAD全部NPTH圆孔 {len(holes)}，源NPTH圆孔 {len(source)}，唯一坐标/孔径匹配 {matched}；缺失或冲突 {ambig}，未知源孔 {unknown}。' 
            +'以全部NPTH覆盖定位孔子集，仅核对设计钻孔层及明确非镀孔角色，不判实际孔用途、镀性、成品孔及验收。',first,f'{matched}/{len(holes)} 个','封装 NPTH 定位孔存在于钻孔层')
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError):
        return Result('待补证据','原生孔清单或制造孔身份不完整。')
