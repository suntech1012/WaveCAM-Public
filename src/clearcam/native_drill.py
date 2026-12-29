"""Strict KiCad Excellon dialect tool-attribute evidence. MixedPlating is
not a standard XNC file function; no inference from filenames/diameters."""
import re
from collections import Counter

_GEN=re.compile(r";[ \t]*#@![ \t]*TF\.GenerationSoftware,KiCad,Pcbnew,[!-~]+",re.I)
_GEN_WAVECAM=re.compile(r";[ \t]*#@![ \t]*TF\.GenerationSoftware,WaveCAM,WaveCAM,[0-9.]+",re.I)
_TAG=re.compile(r";[ \t]*#@![ \t]*TA\.AperFunction,([^*%\r\n]+)",re.I)
_TOOL=re.compile(r"T([0-9]{1,5})C([0-9]+(?:\.[0-9]+)?)",re.I)
_ANY_TOOL=re.compile(r"T([0-9]{1,5}).*C[0-9.]+",re.I)
_ROLE={
 ("plated","pth","viadrill"):(True,"via"),
 ("plated","pth","componentdrill"):(True,"component"),
 ("nonplated","npth","componentdrill"):(False,"component"),
}


def apply_native_drill(layer,text):
    lines=text.splitlines()
    try:start=next(i for i,l in enumerate(lines) if l.strip().upper()=="M48")
    except StopIteration:return
    try:end=next(i for i,l in enumerate(lines[start+1:],start+1) if l.strip().upper() in {"%","M95"})
    except StopIteration:return
    header=[l.strip() for l in lines[start+1:end] if l.strip()]
    kicad=sum(bool(_GEN.fullmatch(l)) for l in header)
    wavecam=sum(bool(_GEN_WAVECAM.fullmatch(l)) for l in header)
    if kicad+wavecam!=1:return
    role=layer.file_function
    mixed=bool(role and role[0]=="mixedplating")
    if mixed and wavecam:return
    single=bool(role and role[0] in {"plated","nonplated"} and layer.drill_plated is not None)
    if not (mixed or single):return
    names=Counter();mapped={};purpose={};pending=None;issues=False
    for l in header:
        tag=_TAG.fullmatch(l)
        if tag:
            # Multiple consecutive declarations cannot be associated uniquely.
            pending=False if pending is not None else _ROLE.get(tuple(x.strip().casefold() for x in tag[1].split(",")),False)
            continue
        match=_TOOL.fullmatch(l)
        broad=_ANY_TOOL.fullmatch(l)
        if broad:
            code=int(broad[1]);names[code]+=1
            if match and pending and names[code]==1:
                value,kind=pending
                if single and value!=layer.drill_plated:
                    mapped[code]=None;issues=True
                else:
                    mapped[code]=value;purpose[code]=kind
            elif pending is not None or mixed or names[code]>1:
                mapped[code]=None;issues=True
            if names[code]>1:mapped[code]=None;purpose.pop(code,None);issues=True
        # Require adjacency to a tool definition; no leaking to later tools.
        pending=None
    for l in lines[end+1:]:
        m=_ANY_TOOL.fullmatch(l.strip())
        if m:
            code=int(m[1]);mapped[code]=None;purpose.pop(code,None);issues=True
    used={f.aperture.code for f in layer.flashes+layer.draws}
    if mixed:
        for code in used-set(mapped):mapped[code]=None;issues=True
        # Native KiCad mixed header explicitly supplies span; only PTH/NPTH
        # tags in this subset are eligible. Board stack is checked downstream.
        if len(role)==3 and all(re.fullmatch(r"[1-9][0-9]{0,3}",x) for x in role[1:]) and int(role[1])==1<int(role[2]):
            layer.drill_span=(1,int(role[2]));layer.drill_depth="through"
        else:
            mapped={code:None for code in used|set(mapped)};purpose={};issues=True
        layer.native_drill_dialect="kicad_mixed"
    else:layer.native_drill_dialect="wavecam_single" if wavecam else "kicad_single"
    layer.native_drill_plating=mapped
    layer.native_drill_function={k:v for k,v in purpose.items() if mapped.get(k) is not None}
    if issues:layer.warnings.append("原生 KiCad 钻孔刀具属性不完整或冲突；相关孔镀性待补证据")
