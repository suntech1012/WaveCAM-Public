"""ODB++ design-only package PIN S and source .smd attribute proof.

No promotion of preview geometry, physical solder quality or export permissions.
Uses source record identities, not inferred footprint names or electrical nets.
"""
from collections import Counter
from hashlib import sha256
import json,re
from .odb_toeprints import _records
from .odb_pin_features import _feature_index,_FEATURES
from .dfm_company import Result
from .model import Board


def _digest(value):
    return sha256(json.dumps(value,sort_keys=True,default=str,allow_nan=False,separators=(",",":")).encode("utf8")).hexdigest()


def _binding(board):
    # Bound to this imported design snapshot and the already verified raw links.
    return _digest([board.preview_only_reason,board.name,
        [(c.refdes,c.side,c.x,c.y,c.footprint,c.mount_type,c.part_number) for c in board.components],
        [(l.name,l.kind,l.object_count,l.negative) for l in board.layers],
        board.reported_odb_pins,board.reported_odb_features])


def _surface_types(blob):
    packages=[]
    for t in _records(blob):
        if t[0]=="PKG":packages.append([])
        elif t[0]=="PIN":
            if not packages or len(t)<8 or t[2] not in {"S","T","B"}:raise ValueError("unverified package pin type")
            packages[-1].append((t[1],t[2]))
    return packages


def _explicit_smd_indices(blob,default_units):
    # Independently validate the full raw feature index sequence. Missing F is
    # permitted by the ODB++ specification; known declared F still checked.
    _feature_index(blob,set(),default_units=default_units,allow_missing_count=True)
    attrs={};index=0;out=set()
    for line in blob.decode("latin1").splitlines():
        head,*tail=line.split(";",2);fields=head.split()
        if not fields:continue
        token=fields[0]
        if token.startswith("@"):
            if len(fields)!=2 or not re.fullmatch(r"@\d+",token):raise ValueError("bad attribute declaration")
            key=int(token[1:])
            if key in attrs:raise ValueError("duplicate attribute index")
            attrs[key]=fields[1]
        if token in _FEATURES:
            smd_id=[str(i) for i,v in attrs.items() if v==".smd"]
            if len(smd_id)>1:raise ValueError("duplicate .smd declaration")
            if smd_id and tail:
                entries=[s.strip() for s in tail[0].split(",")]
                relevant=[s for s in entries if s.split("=",1)[0]==smd_id[0]]
                if relevant:
                    if relevant!=smd_id or token!="P" or len(fields)<5 or fields[4]!="P":
                        raise ValueError("invalid .smd source flash")
                    out.add(index)
            index+=1
    return out


def associate_smd_attributes(board,files,base,layers,notes,*,default_units):
    pins=board.reported_odb_pins;features=board.reported_odb_features
    if not pins or not features:return
    eda=files.get(base+"eda/data")
    if not eda:return
    try:
        packages=_surface_types(eda)
        adopted={(c.side,c.refdes):c for c in board.components}
        if len(adopted)!=len(board.components) or not adopted:return
        raw_components={};expected={};seen=set()
        for _,(name,fields) in layers:
            if name not in {"comp_+_top","comp_+_bot"}:continue
            if (fields.get("TYPE"),fields.get("CONTEXT"),fields.get("POLARITY"))!=("COMPONENT","BOARD","POSITIVE"):return
            side="T" if name.endswith("_top") else "B"
            if side in seen:return
            seen.add(side);blob=files.get(base+"layers/"+name+"/components")
            if blob is None:return
            ordinal=-1
            for t in _records(blob):
                if t[0]!="CMP":continue
                ordinal+=1
                if len(t)!=8:return
                p=int(t[1]);ref=t[6];key=("top" if side=="T" else "bottom",ref)
                if key not in adopted or key in raw_components or not 0<=p<len(packages):return
                raw_components[key]=(side,ordinal,p)
                for idx,(pin,kind) in enumerate(packages[p]):
                    expected[(side,ordinal,idx)]=(ref,p,pin,kind)
        if set(adopted)!=set(raw_components):return
        observed={};matched={};non_smd=0
        for table in ("matched","unresolved"):
            for row in pins[table]:
                key=(row["side"],row["component_ordinal"],row["pin_index"])
                exp=expected.get(key)
                if (not exp or key in observed or tuple(row[k] for k in ("ref","package_index","pin_name"))!=exp[:3]):return
                observed[key]=exp[3]
                if exp[3]=="S":
                    if table=="matched":matched[key]=row
                else:non_smd+=1
        if set(expected)!=set(observed) or len(observed)!=pins["source_records"]:return
        smd_count=sum(k=="S" for k in observed.values())
        if not smd_count:return
        raw_sets={}
        matrix_info={name:fields for _,(name,fields) in layers}
        for side,layer in features["global_outer_layers"].items():
            if not layer or matrix_info.get(layer,{}).get("POLARITY")!="POSITIVE" or matrix_info.get(layer,{}).get("CONTEXT")!="BOARD":return
            f=files.get(base+"layers/"+layer+"/features")
            if not f:return
            raw_sets[layer]=_explicit_smd_indices(f,default_units)
        mapped=set();unproven=0;first=None
        for row in features["pins"]:
            key=(row["side"],row["component_ordinal"],row["pin_index"])
            if key not in matched:continue
            if row.get("feature_state")!="center_agrees":
                unproven+=1;continue
            outer=features["global_outer_layers"][row["side"]]
            links=[q for q in row["feature_links"] if q.get("layer")==outer and q.get("kind")=="P"
                   and q.get("fid_type")=="C" and q.get("feature_polarity")=="P" and q.get("layer_polarity")=="POSITIVE"
                   and not q.get("issue") and q.get("center_offset_mm",1) <= .002]
            if (len(links)!=1 or links[0]["feature_index"] not in raw_sets[outer]
                    or any(q.get("layer_type")=="DRILL" for q in row["feature_links"])):
                unproven+=1;continue
            k=(outer,links[0]["feature_index"])
            if k in mapped:return
            mapped.add(k);first=first or (row["x_mm"],row["y_mm"])
        source={(layer,i) for layer,ids in raw_sets.items() for i in ids}
        verified=len(mapped);extra=len(source-mapped)
        original=smd_count
        complete=(verified==original==len(matched)==len(source) and not unproven and not extra)
        report=dict(source="embedded ODB++ EDA package PIN and outer feature .smd",
                    scope="nominal_design_attribute_only",components=len(adopted),all_pins=len(observed),
                    surface_pins=original,matched_surface_pins=len(matched),verified_smd=verified,
                    excluded_non_surface=non_smd,explicit_source_smd=len(source),unmatched_source_smd=extra,
                    unproven_surface=original-verified,complete=complete,point=first)
        source_paths=[base+"eda/data",base+"layers/comp_+_top/components",base+"layers/comp_+_bot/components"]
        source_paths += [base+"layers/"+layer+"/features" for layer in raw_sets]
        report["source_sha256"]={k:sha256(files[k]).hexdigest() for k in source_paths if files.get(k) is not None}
        report["binding"]=_binding(board)
        report["seal"]=_digest(report)
        board.reported_odb_smd=report
        notes.add("ODB++ source SMD property proof only; production geometry/export still preview")
    except (ValueError,OSError,KeyError,IndexError,TypeError,ArithmeticError,AttributeError):
        return


def result(board):
    a=board.reported_odb_smd
    if not a:return None
    try:
        if (not board.preview_only_reason or a["binding"]!=_binding(board)
                or a.get("seal")!=_digest({k:v for k,v in a.items() if k!="seal"})):return None
        status="规则判定符合" if a["complete"] else "已实测·待补证据"
        note=(f"原生ODB++设计元件 {a['components']}，完整封装引脚索引 {a['all_pins']}；"
              f"明确 PIN S 表面焊盘 {a['surface_pins']}，"
              f"EDA/FID与外层原文.smd正属性一一对应 {a['verified_smd']}，"
              f"明确非表面引脚 {a['excluded_non_surface']} 不属于本项；"
              f"表面焊盘未证实 {a['unproven_surface']}，额外源.smd {a['unmatched_source_smd']}。"
              "仅审同一ODB++源设计属性；不确认实装、钻孔/铜形制造质量或允许生产导出。")
        return Result(status,note,a["point"],f"{a['verified_smd']}/{a['surface_pins']} 个源焊盘","原生SMD焊盘属性")
    except (ValueError,KeyError,TypeError,ArithmeticError,AttributeError):return None
