"""Local, read-only SOP → WaveCAM static model exchange.

Only uses a newly re-audited project, its existing renderer's DATA, and explicit
source bytes. No browser execution, file traversal, remote requests, guessed
models, manufacturing approval or editable work instructions in the exchange.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from html.parser import HTMLParser
from math import isfinite
import io,json,re,zipfile,os

SCHEMA="pcba-sop/reference-scene-package/1"
SCENE_SCHEMA="pcba-sop-interactive-review/1"
MAX_SCENE=32*1024*1024
MAX_INPUT=128*1024*1024
MAX_TOTAL=256*1024*1024
RGB=re.compile(r"rgb_[0-9a-fA-F]{6}\Z")
PIN=re.compile(r"[0-9a-f]{64}\Z")
def require(b,message):
    if not b:raise ValueError(message)
def unique(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,"场景含重复 JSON 字段")
        out[k]=v
    return out
def nonfinite(_):raise ValueError("场景含无效数值")
DECODER=json.JSONDecoder(object_pairs_hook=unique,parse_constant=nonfinite)
class SceneScript(HTMLParser):
    """Extract JSON only from the known, freshly generated viewer script."""
    def __init__(self):super().__init__(convert_charrefs=False);self.inscript=False;self.parts=[];self.scenes=[]
    def handle_starttag(self,tag,attrs):
        if tag=="script":self.inscript=True;self.parts=[]
    def handle_data(self,data):
        if self.inscript:self.parts.append(data)
    def handle_endtag(self,tag):
        if tag=="script" and self.inscript:
            self.inscript=False;txt="".join(self.parts).lstrip()
            # Exact SOP renderer initializer, no scanning arbitrary JS statements.
            m=re.match(r'(?:"use strict";\s*)?const DATA\s*=\s*',txt)
            if m:
                scene,n=DECODER.raw_decode(txt,m.end())
                require(txt[n:].lstrip().startswith(";"),"场景初始化器无效")
                self.scenes.append(scene)
            self.parts=[]
def extract_renderer_data(html):
    require(isinstance(html,str) and len(html.encode("utf8"))<=MAX_SCENE,"当前3D场景过大")
    parser=SceneScript();parser.feed(html);parser.close()
    require(len(parser.scenes)==1,"当前3D场景无法导出")
    scene=parser.scenes[0]
    require(isinstance(scene,dict) and scene.get("schema")==SCENE_SCHEMA and scene.get("production_approved") is False,"仅支持名义静态工程参考")
    return scene

def _pin(data):
    return {"bytes":len(data),"sha256":sha256(data).hexdigest()}
def _num(x):
    return type(x) in (int,float) and isfinite(x) and abs(x)<100000
def _vec(x,n):
    return isinstance(x,list) and len(x)==n and all(_num(v) for v in x)
def _label(x):
    return isinstance(x,str) and 0<len(x)<=128 and not any(ord(c)<32 or c in "<>&" for c in x)
def _select_scene(scene,sources):
    """Whitelisted static mesh fields only; no SOP steps, photos or text."""
    require(isinstance(scene,dict) and scene.get("schema")==SCENE_SCHEMA and scene.get("production_approved") is False,"不是未批准的静态参考场景")
    draft=scene.get("draft",{})
    pins=draft.get("sources",{})
    require(draft.get("production_approved") is False and set(pins)==set(sources)
        and all(isinstance(pins[k],dict) and pins[k].get("sha256")==v["sha256"] for k,v in sources.items()),
        "三维模型来源与当前产品三源文件不一致，或缺补充来源")
    b=scene.get("board",{});bounds=b.get("bounds")
    require(_vec(bounds,4) and bounds[0]<bounds[2] and bounds[1]<bounds[3] and _num(b.get("thickness")) and b["thickness"]>0,"板框/板厚未知")
    dip=scene.get("models",[]);smt=scene.get("smt_models",[]);assets=scene.get("smt_assets",{})
    require(isinstance(dip,list) and isinstance(smt,list) and isinstance(assets,dict) and 0<len(dip)+len(smt)<=1000,"当前3D没有可交换的实体参考模型")
    # The current WaveCAM renderer accepts native RGB materials. Never silently
    # recolor or invent a model to make an export appear complete.
    model_refs=set();faces=0;dout=[];sout=[];aout={}
    def common(m):
        require(isinstance(m,dict) and _label(m.get("ref")) and m["ref"] not in model_refs
            and m.get("side") in ("top","bottom") and isinstance(m.get("source_sha256"),str)
            and PIN.fullmatch(m["source_sha256"]) and m.get("production_approved",False) is False,"模型身份/面无效")
        model_refs.add(m["ref"])
    for m in dip:
        common(m);ts=m.get("triangles")
        require(isinstance(ts,list) and ts,"插件模型无网格")
        for tri in ts:
            require(isinstance(tri,list) and len(tri)==2 and isinstance(tri[0],str) and RGB.fullmatch(tri[0]) and isinstance(tri[1],list) and len(tri[1])==3 and all(_vec(p,3) and bounds[0]-25<=p[0]<=bounds[2]+25 and bounds[1]-25<=p[1]<=bounds[3]+25 and abs(p[2])<=100 for p in tri[1]),"插件模型非原色或坐标异常")
        faces+=len(ts)
        dout.append({k:m[k] for k in ("ref","side","source_sha256","triangles")} | {"production_approved":False})
    for m in smt:
        common(m);name=m.get("asset");require(_label(name) and name in assets and _vec(m.get("xy"),2) and bounds[0]<=m["xy"][0]<=bounds[2] and bounds[1]<=m["xy"][1]<=bounds[3] and _num(m.get("angle")),"贴片位置无效")
        a=assets[name]
        require(isinstance(a,dict) and a.get("name",name)==name and a.get("source_sha256")==m["source_sha256"],"贴片模型资产来源不一致")
        if name not in aout:
            v=a.get("vertices");f=a.get("faces")
            require(isinstance(v,list) and v and all(_vec(p,3) and max(map(abs,p))<=100 for p in v) and isinstance(f,list) and f,"贴片模型网格无效")
            require(all(isinstance(x,list) and len(x)==2 and isinstance(x[0],str) and RGB.fullmatch(x[0]) and isinstance(x[1],list) and len(x[1])==3 and all(type(i) is int and 0<=i<len(v) for i in x[1]) for x in f),"贴片模型非原色或索引异常")
            aout[name]=dict(name=name,source_sha256=a["source_sha256"],vertices=v,faces=f)
        faces+=len(aout[name]["faces"])
        sout.append({k:m[k] for k in ("ref","side","xy","angle","asset","source_sha256")} | {"production_approved":False})
    require(faces<=500_000,"装配参考三角面数超限")
    lic=scene.get("model_license_text")
    require(isinstance(lic,str) and 0<len(lic)<=65536,"缺少模型授权声明")
    return dict(schema=SCENE_SCHEMA,production_approved=False,board=dict(bounds=bounds,thickness=b["thickness"]),
        models=dout,smt_models=sout,smt_assets=aout,draft=dict(sources=sources,production_approved=False),
        reference_license=str(scene.get("reference_license",""))[:500],model_license_text=lic)

def write_exchange(path,scene,raw_sources,source_records):
    """Atomic create with no overwrite. Optional CAD/license bytes must be pinned too."""
    require(isinstance(raw_sources,dict) and isinstance(source_records,dict)
        and {"gerber","bom","cpl"}<=set(raw_sources)<={"gerber","bom","cpl","cad","license"}
        and set(raw_sources)==set(source_records),"只支持同版三源及明确补充资料")
    require(all(isinstance(v,bytes) and 0<len(v)<=MAX_INPUT for v in raw_sources.values()) and sum(map(len,raw_sources.values()))<=MAX_TOTAL,"来源大小超限")
    require(zipfile.is_zipfile(io.BytesIO(raw_sources["gerber"])),"Gerber 请使用原始 ZIP 压缩包")
    sources={}
    for k,v in raw_sources.items():
        pin=_pin(v);saved=source_records[k]
        require(isinstance(saved,dict) and all(saved.get(t)==pin[t] for t in pin),"原始来源校验失败："+k)
        sources[k]=pin
    selected=_select_scene(scene,sources)
    raw=json.dumps(dict(schema=SCHEMA,sources=sources,scene=selected),ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf8")
    require(len(raw)<=MAX_SCENE and len(raw)+sum(map(len,raw_sources.values()))<=MAX_TOTAL,"交换包超限")
    p=Path(path);require(p.suffix.lower()==".wcsop","请选择 .wcsop 交换包")
    # Build fully in memory so a validation or serialization error leaves no destination.
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("scene.json",raw)
        for k,v in raw_sources.items():z.writestr("inputs/"+k,v)
    with p.open("xb") as f:f.write(buf.getvalue())
    return dict(path=str(p),reference_count=len(selected["models"])+len(selected["smt_models"]),production_approved=False,sha256=sha256(buf.getvalue()).hexdigest())

