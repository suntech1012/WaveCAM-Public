"""Import a local SOP static reference scene, never execute third-party HTML.

A portable package carries scene JSON plus exact Gerber archive, BOM and CPL
(and CAD/license when declared). The current board is independently reparsed
and compared byte-for-byte and primitive-for-primitive before using any poses.
This is a reference exchange, not automatic matching or production approval.
"""
from hashlib import sha256
from pathlib import Path,PurePosixPath
from tempfile import TemporaryDirectory
from math import isfinite
from collections import Counter
import io,json,re,zipfile

MAX_FILE=128*1024*1024
MAX_SCENE=32*1024*1024
MAX_TOTAL=256*1024*1024
MAX_MODELS=1000
MAX_TRIANGLES=500_000
MATERIAL=re.compile(r"rgb_[0-9a-fA-F]{6}\Z")
DIGEST=re.compile(r"[0-9a-f]{64}\Z")
def need(ok,message):
    if not ok:raise ValueError(message)
def num(x):
    return type(x) in (int,float) and isfinite(x) and abs(x)<100000
def vec(v,n):
    return isinstance(v,list) and len(v)==n and all(num(x) for x in v)
def safe_label(x):
    return isinstance(x,str) and 0<len(x)<=128 and not any(ord(c)<32 or c in '<>&' for c in x)
def load_json(data):
    def pairs(items):
        result={}
        for k,v in items:
            need(k not in result,"装配参考 JSON 含重复字段")
            result[k]=v
        return result
    return json.loads(data.decode("utf-8-sig"),object_pairs_hook=pairs,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError("非有限模型数值")))

def filehash(p):
    p=Path(p)
    need(p.is_file() and p.stat().st_size<=MAX_FILE,"图层源文件缺失或过大")
    return sha256(p.read_bytes()).hexdigest()

def layer_map(board):
    items={}
    for layer in board.layers:
        need(layer.source is not None,"当前工程并非可绑定的 Gerber 源文件")
        key=Path(layer.source).name.casefold()
        need(key not in items,"图层文件重名")
        items[key]=(filehash(layer.source),layer.kind,layer.negative,layer.file_function,
                    layer.copper_level,layer.drill_span,layer.drill_depth,layer.drill_plated,
                    layer.native_paint_order,layer.draws,layer.flashes,layer.regions)
    return items

def ensure_current_board(board,gerber):
    from .project import load_directory
    with zipfile.ZipFile(io.BytesIO(gerber)) as z,TemporaryDirectory(prefix="wavecam-ref-gerber-") as folder:
        entries=[x for x in z.infolist() if not x.is_dir()]
        need(0<len(entries)<=1024 and sum(x.file_size for x in entries)<=MAX_FILE,"Gerber 包超限")
        used=set()
        for item in entries:
            raw=item.filename;p=PurePosixPath(raw)
            name=p.name
            need(not p.is_absolute() and not any(x in ('..','.') for x in p.parts)
                 and not any(c in raw for c in '\\:\0')
                 and safe_label(name) and name.casefold() not in used
                 and item.file_size<=MAX_FILE,"Gerber 包路径或重名不受支持")
            used.add(name.casefold())
            (Path(folder)/name).write_bytes(z.read(item))
        expected=load_directory(folder)
        need(bool(expected.layers) and layer_map(expected)==layer_map(board),
             "装配参考与当前 Gerber 图层或图元不一致")

def load_package(path,board,source_thickness):
    path=Path(path);need(path.stat().st_size<=MAX_TOTAL,"装配参考包过大")
    with zipfile.ZipFile(path) as z:
        infos=z.infolist();names=[x.filename for x in infos]
        need(len(names)==len(set(names)) and 4<=len(names)<=6 and sum(i.file_size for i in infos)<=MAX_TOTAL,
             "装配参考包文件数量或大小异常")
        need('scene.json' in names and z.getinfo('scene.json').file_size<=MAX_SCENE,"缺少或过大的场景")
        data=load_json(z.read('scene.json'))
        need(data.get('schema')=='pcba-sop/reference-scene-package/1',"不是 SOP 装配参考包")
        sources=data.get('sources');need(isinstance(sources,dict) and {'gerber','bom','cpl'}<=set(sources)<=
             {'gerber','bom','cpl','cad','license'},"缺少三源校验文件")
        need(set(names)=={'scene.json',*('inputs/'+k for k in sources)},"包内有未知文件")
        scene=data.get('scene');draft=scene.get('draft') if isinstance(scene,dict) else None
        recorded=draft.get('sources') if isinstance(draft,dict) else None
        need(isinstance(recorded,dict) and set(sources)==set(recorded)
             and draft.get('production_approved') is False
             and all(isinstance(recorded[k],dict) and recorded[k].get('sha256')==info.get('sha256')
                     for k,info in sources.items()),"SOP 场景记录与三源声明不一致")
        blobs={}
        for key,info in sources.items():
            entry=z.getinfo('inputs/'+key)
            need(isinstance(info,dict) and entry.file_size<=MAX_FILE and entry.file_size==info.get('bytes')
                 and isinstance(info.get('sha256'),str) and DIGEST.fullmatch(info['sha256']),"输入来源声明异常")
            blob=z.read(entry);need(sha256(blob).hexdigest()==info['sha256'],"来源文件哈希不一致： "+key)
            blobs[key]=blob
        ensure_current_board(board,blobs['gerber'])
        del blobs
    return safe_models(data['scene'],source_thickness)

def safe_models(scene,source_thickness):
    need(isinstance(scene,dict) and scene.get('schema')=='pcba-sop-interactive-review/1'
         and scene.get('production_approved') is False,"仅支持 SOP 静态工程参考场景")
    body=scene.get('board',{});bounds=body.get('bounds')
    need(vec(bounds,4) and bounds[0]<bounds[2] and bounds[1]<bounds[3]
         and num(body.get('thickness')) and abs(body['thickness']-source_thickness)<1e-7,
         "板厚或场景范围不一致")
    def world(p):
        return vec(p,3) and bounds[0]-25<=p[0]<=bounds[2]+25 and bounds[1]-25<=p[1]<=bounds[3]+25 and abs(p[2])<=100
    def xy(p):
        return vec(p,2) and bounds[0]<=p[0]<=bounds[2] and bounds[1]<=p[1]<=bounds[3]
    dip=scene.get('models');smt=scene.get('smt_models');assets=scene.get('smt_assets')
    need(isinstance(dip,list) and isinstance(smt,list) and isinstance(assets,dict)
         and 0<len(dip)+len(smt)<=MAX_MODELS and len(assets)<=MAX_MODELS,"模型数量超限")
    seen=set();count=0;out_dip=[];out_smt=[];out_assets={};pins={}
    def common(m):
        need(isinstance(m,dict) and safe_label(m.get('ref')) and m['ref'] not in seen
             and m.get('side') in ('top','bottom') and isinstance(m.get('source_sha256'),str)
             and DIGEST.fullmatch(m['source_sha256']) and m.get('production_approved',False) is False,
             "模型位号、面或来源异常")
        seen.add(m['ref'])
    for m in dip:
        common(m);tris=m.get('triangles')
        need(isinstance(tris,list) and 0<len(tris)<=MAX_TRIANGLES,"插件三角网格无效")
        count+=len(tris)
        for t in tris:
            need(isinstance(t,list) and len(t)==2 and isinstance(t[0],str) and MATERIAL.fullmatch(t[0])
                 and isinstance(t[1],list) and len(t[1])==3 and all(world(p) for p in t[1]),"插件模型顶点或原色无效")
        out_dip.append({k:m[k] for k in ('ref','side','source_sha256','triangles')})
    for name,a in assets.items():
        need(safe_label(name) and isinstance(a,dict) and a.get('name',name)==name and isinstance(a.get('source_sha256'),str)
             and DIGEST.fullmatch(a['source_sha256']),"模型资产名称或来源无效")
        vertices=a.get('vertices');faces=a.get('faces')
        need(isinstance(vertices,list) and 0<len(vertices)<=MAX_TRIANGLES and all(vec(v,3) and max(map(abs,v))<=100 for v in vertices)
             and isinstance(faces,list) and 0<len(faces)<=MAX_TRIANGLES,"资产网格无效")
        for t in faces:
            need(isinstance(t,list) and len(t)==2 and isinstance(t[0],str) and MATERIAL.fullmatch(t[0])
                 and isinstance(t[1],list) and len(t[1])==3 and all(type(i) is int and 0<=i<len(vertices) for i in t[1]),"资产三角面无效")
        out_assets[name]=dict(name=name,**{k:a[k] for k in ('source_sha256','vertices','faces')})
        pins[name]=len(faces)
    for m in smt:
        common(m);asset=m.get('asset')
        need(isinstance(asset,str) and asset in assets and assets[asset]['source_sha256']==m['source_sha256']
             and xy(m.get('xy')) and num(m.get('angle')),"贴片坐标或资产来源无效")
        count+=pins[asset]
        out_smt.append({k:m[k] for k in ('ref','side','xy','angle','asset','source_sha256')})
    need(count<=MAX_TRIANGLES,"装配参考渲染面数超限")
    return dict(models=out_dip,smt_models=out_smt,smt_assets=out_assets,reference_count=len(seen),source_bounds=bounds)

def bind_reference(payload,source,path):
    """Single-board reference only; a panel never silently gets untransformed poses."""
    data=load_package(path,source,payload['board']['thickness'])
    bounds=data.pop("source_bounds")
    need(all(abs(a-b)<.01 for a,b in zip(bounds,payload["board"]["bounds"])), "SOP 参考外形与当前 Gerber 不一致")
    return dict(payload,**data)


def _panel_source_bounds(source,payload,result):
    """Requalify the exact live planner snapshot before using its rigid cell transforms."""
    from .panelplan import measure_profile,plan_panel,copper_stack_error
    p=result.plan
    need(p is not None and not p.export_block_reason and not p.array_reference_only
         and not p.preview_bridge_holes and not p.pending_edge_bridges
         and not source.preview_only_reason and not result.board.preview_only_reason,
         "当前拼板不是可核验的保留板体")
    mode=p.alternate
    # Legacy column/row aliases have different artwork-side conventions. Do not
    # attach assembly meshes to a transform whose physical handedness is ambiguous.
    need(mode in {"none","turn_x","turn_y","flip_x","flip_y"}
         and mode==result.params.alternate,"不支持含义不明确的旧拼板方向")
    profile=measure_profile(source)
    b=profile.bounds;bounds=(b.left,b.bottom,b.right,b.top)
    need(not profile.export_block_reason and len(p.unit)==4
         and all(abs(a-b)<1e-7 for a,b in zip(bounds,p.unit)),"原板轮廓或排布尺寸已修改")
    need(p.profile==profile and not copper_stack_error(source.layers),"原板轮廓或铜层叠序不一致")
    # Physical board turns may exchange only fully declared, two-layer copper.
    if mode in {"flip_x","flip_y"} and any(cell[2] for cell in p.cells):
        copper=[l for l in source.layers if l.kind in {"顶层线路","底层线路","内层线路"}]
        need(len(copper)==2 and {l.kind:l.copper_level for l in copper}=={"顶层线路":1,"底层线路":2}
             and not any(l.kind=="钻孔" and (l.drill_depth in {"blind","buried","unknown"}
                         or l.drill_span not in (None,(1,2))) for l in source.layers),
             "仅支持已确认叠序的双面板实际翻面；多层板请选择同面 180°")
    actual=payload["board"]["bounds"]
    need(len(actual)==4 and all(abs(a-b)<.01 for a,b in zip(actual,p.panel)),
         "3D 板体与当前拼板范围不一致")
    # Reuse the existing CAM planner against the same source and parameters,
    # rather than trusting a stale plan or doing a second placement algorithm.
    now=plan_panel(source,result.params,profile)
    need(not now.export_block_reason and now.unit==p.unit and now.panel==p.panel
         and now.cells==p.cells and now.alternate==mode,
         "拼板方案发生变化，请重新打开3D预览")
    need(len(p.cells)==result.params.cols*result.params.rows and len(p.cells)>0,
         "拼板单元数量异常")
    return bounds


def _panel_models(single,plan,panel_bounds):
    """Rigid, right-handed instancing of the verified single-board source.

    Flip on one planar axis is a 180° physical turn: its Z sign changes too.
    DIP surface triangles remain full geometry, including through pins. SMT
    models use the same source asset once with an instance pose per unit.
    """
    from .panelplan import cell_transform
    dip,smt,assets=single['models'],single['smt_models'],single['smt_assets']
    cells=plan.cells
    count=len(cells)*(len(dip)+len(smt))
    triangles_per_cell=sum(len(m['triangles']) for m in dip)+sum(
        len(assets[m['asset']]['faces']) for m in smt)
    triangles=count and len(cells)*triangles_per_cell
    # Apply both caps to the full expanded panel, BEFORE allocating any
    # transformed triangles. Never silently trim some component locations.
    need(0<count<=MAX_MODELS and 0<triangles<=MAX_TRIANGLES,
         "整板装配参考超过轻量3D模型或渲染面数上限，请缩小拼板")
    out_dip=[];out_smt=[];seen=set();used_assets={}
    l,b,r,t=panel_bounds
    def instance_ref(ref,n):
        instance=f"{ref}@{n}"
        need(safe_label(instance) and instance not in seen,"拼板模型位号冲突")
        seen.add(instance)
        return instance
    for n,(dx,dy,alt) in enumerate(cells,1):
        sx,sy,ox,oy=cell_transform(plan.unit,dx,dy,alt,plan.alternate)
        sz=sx*sy
        need(sx in (-1,1) and sy in (-1,1) and num(ox) and num(oy),"拼板变换异常")
        def side(src):
            return src if sz==1 else {"top":"bottom","bottom":"top"}[src]
        def world(point):
            x,y,z=point;pt=[sx*x+ox,sy*y+oy,sz*z]
            need(vec(pt,3) and l-25<=pt[0]<=r+25 and b-25<=pt[1]<=t+25,
                 "拼板插件网格超出可核验范围")
            return pt
        def xy(p):
            x,y=p;pt=[sx*x+ox,sy*y+oy]
            need(vec(pt,2) and l-.01<=pt[0]<=r+.01 and b-.01<=pt[1]<=t+.01,
                 "拼板贴片定位超出当前板体")
            return pt
        for m in dip:
            out_dip.append(dict(m,ref=instance_ref(m['ref'],n),source_ref=m['ref'],cell=n,
                                side=side(m['side']),
                                triangles=[[mat,[world(pt) for pt in tri]] for mat,tri in m['triangles']]))
        for m in smt:
            # Transform the local +X basis exactly as build_panel does; the
            # SOP renderer uses the new side to mirror local Y and Z.
            angle=m['angle']
            if sx==-1:angle=180-angle
            if sy==-1:angle=-angle
            used_assets[m['asset']]=assets[m['asset']]
            out_smt.append(dict(m,ref=instance_ref(m['ref'],n),source_ref=m['ref'],cell=n,
                                side=side(m['side']),xy=xy(m['xy']),angle=angle%360))
    return dict(models=out_dip,smt_models=out_smt,smt_assets=used_assets,
                reference_count=count,reference_cells=len(cells),
                reference_per_cell=len(dip)+len(smt),reference_triangles=triangles)


def bind_panel_reference(payload,source,path,result):
    """Load the same local SOP package against the *single* original, then instance."""
    bounds=_panel_source_bounds(source,payload,result)
    single=bind_reference({"board":{"bounds":bounds,"thickness":payload["board"]["thickness"]}},
                          source,path)
    data=_panel_models(single,result.plan,payload["board"]["bounds"])
    return dict(payload,**data)
