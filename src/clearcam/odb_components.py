"""Clean-room subset of ODB++Design 8.1 component placement (§ layer components,
pp.149–153) and package index (§ eda/data). Design geometry only.
"""
from collections import Counter
from math import isfinite
import re

from .model import Component


_MOUNTS={"0":"Other","1":"SMT","2":"THMT","3":"PressFit"}
_NAME=re.compile(r"[!-~]{1,256}\Z")


def package_names(data):
    """Retain record order, never shift indices on malformed names."""
    if not data:return []
    out=[]
    for line in data.splitlines():
        if not re.match(rb"^PKG(?:[ \t]|$)",line):continue
        parts=line.split(b";",1)[0].split()
        name=parts[1].decode("ascii",errors="replace") if len(parts)>1 else ""
        out.append(name if _NAME.fullmatch(name) else "")
        if len(out)>100000:raise ValueError("ODB++ package count exceeds limit")
    return out


def component_records(data, side, packages, source, *, default_units=None):
    """Read explicit CMP coordinates and metadata, never infer actual body size."""
    if side not in {"top","bottom"}:raise ValueError("invalid component side")
    if not data:return []
    lines=data.decode("latin-1").splitlines()
    unit_lines=[line.strip() for line in lines if re.match(r"^\s*UNITS\b",line)]
    if not unit_lines and default_units in {"MM","INCH"}:
        # Use product-model default only in validated ODB archive context.
        scale=25.4 if default_units=="INCH" else 1.
    elif len(unit_lines)==1 and unit_lines[0] in {"UNITS=MM","UNITS=INCH"}:
        scale=25.4 if unit_lines[0].endswith("INCH") else 1.
    else:
        raise ValueError("component layer requires explicit or validated product-model UNITS")
    attrs={}; seen_names=Counter(); out=[]; started=False
    for line in lines:
        line=line.strip()
        if line.startswith("@") and not started:
            m=re.fullmatch(r"@(\d+)\s+(\S+)",line)
            if not m:continue
            index,name=m.groups()
            if index in attrs:raise ValueError("duplicate component attribute index")
            attrs[index]=name
            seen_names[name]+=1
            continue
        if not line.startswith("CMP "):continue
        started=True
        fields,*tail=line.split(";",2)
        parts=fields.split()
        if len(parts)!=8:raise ValueError("malformed CMP record")
        _,pkg,x,y,angle,mirror,ref,part=parts
        if not (re.fullmatch(r"\d{1,8}",pkg) and mirror in {"N","M"}
                and _NAME.fullmatch(ref) and _NAME.fullmatch(part)):
            raise ValueError("invalid CMP package, identity or mirror")
        pos=(float(x)*scale,float(y)*scale)
        rot=float(angle)
        if not all(isfinite(v) for v in (*pos,rot)) or max(map(abs,pos))>1_000_000:
            raise ValueError("invalid component coordinate or rotation")
        index=int(pkg)
        mounts=[]; flags=[]
        for entry in (tail[0].strip().split(",") if tail else []):
            key,has,value=entry.strip().partition("=")
            name=attrs.get(key)
            if name==".comp_mount_type" and seen_names[name]==1:
                mounts.append(_MOUNTS.get(value,"") if has else "")
            if name==".no_pop" and seen_names[name]==1:
                flags.append(True if not has else None)
        mount=mounts[0] if len(mounts)==1 else ""
        dnp=flags[0] if len(flags)==1 else None
        package=packages[index] if index<len(packages) else ""
        out.append(Component(refdes=ref,x=pos[0],y=pos[1],rotation=(-rot)%360,
                             side=side,placement_source=source,rotation_known=True,
                             footprint=package,mount_type=mount,part_number=part,
                             mirrored=mirror=="M",do_not_populate=dnp))
        if len(out)>100000:raise ValueError("ODB++ component count exceeds limit")
    return out


def associate_odb_placements(board, files, base, layers, notes, *, default_units=None):
    packages=package_names(files.get(base+"eda/data"))
    candidates=[]
    for _,(name,fields) in layers:
        if (fields.get("TYPE")!="COMPONENT" or fields.get("CONTEXT")!="BOARD"
                or fields.get("POLARITY")!="POSITIVE"
                or name not in {"comp_+_top","comp_+_bot"}):
            continue
        key=base+"layers/"+name+"/components"
        if files.get(key) is None:
            notes.add(f"{name}: component file missing or unsupported")
            continue
        try:
            candidates.extend(component_records(files[key],"top" if name.endswith("_top") else "bottom",
                                                packages,"odb++:"+name,default_units=default_units))
        except (ValueError,OverflowError) as exc:
            notes.add(f"{name}: component records not adopted: {str(exc)[:100]}")
    refs=Counter(c.refdes.casefold() for c in candidates)
    board.components=[c for c in candidates if refs[c.refdes.casefold()]==1]
    if len(board.components)!=len(candidates):
        notes.add("ODB++ duplicate component identities excluded")
    if board.components:
        board.centroid_source="ODB++Design: embedded component placement"
