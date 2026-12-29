"""Versioned, explicit, local manufacturing route profiles.

A template is not proof of a board revision until an engineer adopts it.
Unknown or omitted values NEVER mean no process.
"""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

# Material-specific and design-interpretation flags are deliberately excluded.
ROUTE_KEYS=frozenset({"smt","dip","tht_reflow","auto_insert","test","coating","laser",
                      "glue","potting","pressfit","wire","forming","fastener","adhesive"})
SETTINGS={"wave_side":frozenset({"顶层","底层","无"}),"split":frozenset({"V 割","铣槽/锣板","不拼板"})}
_MAX=32768

def _unique(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise ValueError("工艺模板字段重复")
        out[k]=v
    return out

def _valid_text(s,n):
    return isinstance(s,str) and bool(s.strip()) and len(s)<=n and all(x.isprintable() for x in s)

def validate_profile(data):
    if (not isinstance(data,dict) or set(data)!={"schema","kind","name","revision","scope","flags","settings"}
        or type(data["schema"]) is not int or data["schema"]!=1 or data["kind"]!="wavecam-process-route"):
        raise ValueError("工艺路线模板格式或版本不支持")
    for k,n in (("name",100),("revision",40),("scope",180)):
        if not _valid_text(data[k],n):raise ValueError("工艺模板名称、版本及适用范围均须明确")
    f=data["flags"];s=data["settings"]
    if (not isinstance(f,dict) or not set(f)<=ROUTE_KEYS or
        any(v is not None and type(v) is not bool for v in f.values())):
        raise ValueError("工艺模板含未知或非明确的工序字段")
    if (not isinstance(s,dict) or not set(s)<=set(SETTINGS) or
        any(v is not None and (not isinstance(v,str) or v not in SETTINGS[k]) for k,v in s.items())):
        raise ValueError("工艺模板波峰焊/分板值无效")
    return {**data,"flags":dict(f),"settings":dict(s)}

def load_profile(path):
    p=Path(path)
    if p.suffix.casefold()!=".json" or not 0<p.stat().st_size<=_MAX:
        raise ValueError("请选择小于32 KiB 的工艺路线 JSON")
    try:d=json.loads(p.read_text(encoding="utf-8-sig"),object_pairs_hook=_unique)
    except (UnicodeError,RecursionError) as exc:raise ValueError("工艺模板 JSON 无效") from exc
    return validate_profile(d)

def make_profile(name,revision,scope,flags,settings):
    return validate_profile(dict(schema=1,kind="wavecam-process-route",name=name,revision=revision,
        scope=scope,flags={k:flags.get(k) for k in sorted(ROUTE_KEYS)},
        settings={k:settings.get(k) or None for k in SETTINGS}))

def write_profile(path,data):
    d=validate_profile(data);p=Path(path)
    if p.suffix.casefold()!=".json":raise ValueError("工艺模板须为 JSON")
    payload=json.dumps(d,ensure_ascii=False,indent=2).encode("utf-8")
    if len(payload)>_MAX:raise ValueError("工艺模板过大")
    with NamedTemporaryFile(dir=p.parent,prefix=".route-",suffix=".tmp",delete=False) as f:
        temp=Path(f.name);f.write(payload)
    try:os.replace(temp,p)
    finally:
        if temp.exists():temp.unlink()

def apply_profile(current_flags,current_settings,profile,*,confirmed=False):
    d=validate_profile(profile)
    flags=dict(current_flags);settings=dict(current_settings)
    changes=[]
    for k,v in d["flags"].items():
        if v is not None and flags.get(k)!=v:
            changes.append((k,flags.get(k),v))
            if confirmed:flags[k]=v
    for k,v in d["settings"].items():
        if v is not None and (settings.get(k) or None)!=v:
            changes.append((k,settings.get(k) or None,v))
            if confirmed:settings[k]=v
    return flags,settings,changes

def matching_profile_keys(profile,flags,settings):
    if not profile:return ()
    d=validate_profile(profile)
    keys=[k for k,v in d["flags"].items() if type(v) is bool and flags.get(k) is v]
    if d["settings"].get("wave_side") is not None and settings.get("wave_side")==d["settings"]["wave_side"]:
        keys.append("wave")
    if d["settings"].get("split") is not None and settings.get("split")==d["settings"]["split"]:
        keys.append("panel")
    return tuple(sorted(keys))
