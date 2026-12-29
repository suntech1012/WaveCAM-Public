"""ODB++ EDA FID to raw layer feature record, selected step only.
No reconstructed copper or continuity claim. See official spec pp.111-112."""
from collections import Counter, defaultdict
from math import hypot,isfinite
import re

_IDX=re.compile(r"[0-9]{1,8}\Z")
_NAME=re.compile(r"[\w+.-]{1,256}\Z",re.ASCII)
_FEATURES={"P","L","A","S","B","T"}
_COPPER={"SIGNAL","MIXED","POWER_GROUND"}
_MAX=300000
_TOL=.002


def _index(s):
    if not _IDX.fullmatch(s):raise ValueError("invalid index")
    return int(s)


def _lines(data):
    for raw in data.splitlines():
        if len(raw)>65535:raise ValueError("record length limit")
        t=raw.decode("latin1").split(";",1)[0].split()
        if t and not t[0].startswith("#"):yield t


def _fid_refs(data):
    layers=None;refs=defaultdict(list);errors=Counter()
    net=-1;subnet=-1;top=None;n=0
    for t in _lines(data):
        op=t[0]
        if op=="LYR":
            if layers is not None or len(t)<2 or any(not _NAME.fullmatch(x) or x in {".",".."} for x in t[1:]):
                raise ValueError("invalid or duplicate LYR record")
            layers=[x.casefold() for x in t[1:]]
            if len(set(layers))!=len(layers) or len(layers)>4096:raise ValueError("ambiguous LYR names")
        elif op=="NET":
            net+=1;subnet=-1;top=None
        elif op=="SNT":
            subnet+=1;top=None
            if len(t)>=2 and t[1]=="TOP":
                try:
                    if net<0 or len(t)!=5 or t[2] not in {"T","B"}:raise ValueError("invalid TOP")
                    top=(t[2],_index(t[3]),_index(t[4]),net,subnet)
                except ValueError:errors["invalid_snt_top"]+=1
        elif op in {"PKG","PIN","FGR","SRT","SRTF"}:top=None
        elif op=="FID" and top is not None:
            n+=1
            if n>_MAX:raise ValueError("FID record limit")
            try:
                if len(t)!=4 or t[1] not in {"C","L","H"}:raise ValueError("invalid FID")
                refs[top].append((t[1],_index(t[2]),_index(t[3])))
            except ValueError:
                refs[top].append(None);errors["invalid_fid_record"]+=1
    return layers or [],refs,errors,n


def _feature_index(data,wanted,*,default_units=None,allow_missing_count=False):
    """Count source records including skipped features; count a surface once.
    Require validated units and matching declared count when given; never shift on unknown."""
    scale=None;declared=None;out={};symbols={};count=0
    surface=False;contour=False
    for t in _lines(data):
        op=t[0]
        if op.startswith("UNITS"):
            if scale is not None or count or t not in (["UNITS=MM"],["UNITS=INCH"]):raise ValueError("invalid feature units")
            scale=25.4 if t[0].endswith("INCH") else 1.
        elif op=="F":
            if declared is not None or count or len(t)!=2:raise ValueError("invalid feature count")
            declared=_index(t[1])
        elif op.startswith("$"):
            idx=_index(op[1:])
            if idx in symbols or len(t) not in {2,3}:raise ValueError("duplicate or invalid symbol")
            symbols[idx]=t[1]
        elif op in _FEATURES:
            if scale is None and default_units in {"MM","INCH"}:scale=25.4 if default_units=="INCH" else 1.
            if surface or contour or scale is None or (declared is None and not allow_missing_count):raise ValueError("unbounded feature sequence")
            if count in wanted:
                item={"kind":op}
                if op=="P":
                    try:
                        if len(t)<7 or t[4] not in {"P","N"}:raise ValueError("unsupported pad")
                        x,y=float(t[1])*scale,float(t[2])*scale
                        if not all(map(isfinite,(x,y))) or max(abs(x),abs(y))>2000:raise ValueError("invalid center")
                        sym=_index(t[3])
                        if sym not in symbols:raise ValueError("undefined symbol")
                        item.update(x_mm=x,y_mm=y,feature_polarity=t[4],symbol=symbols[sym])
                    except (ValueError,OverflowError):item["error"]="invalid_or_unsupported_pad"
                out[count]=item
            count+=1
            if count>_MAX:raise ValueError("feature count limit")
            if op=="S":surface=True
        elif op=="OB":
            if not surface or contour:raise ValueError("unexpected contour")
            contour=True
        elif op in {"OS","OC"}:
            if not surface or not contour:raise ValueError("unexpected contour segment")
        elif op=="OE":
            if not contour:raise ValueError("unexpected contour end")
            contour=False
        elif op=="SE":
            if not surface or contour:raise ValueError("unexpected surface end")
            surface=False
        elif op.startswith(("@","&","ID=")):continue
        else:raise ValueError("unrecognized feature sequence: "+op[:24])
    if scale is None or (declared is None and not allow_missing_count) or (declared is not None and count!=declared) or surface or contour:
        raise ValueError("feature count, units or structure mismatch")
    return out


def associate_pin_features(board,files,base,matrix_layers,notes,*,default_units=None):
    pin_report=board.reported_odb_pins
    if not pin_report or not pin_report["matched"]:return
    eda=files.get(base+"eda/data")
    if eda is None:return
    layer_names,refs,errors,source_n=_fid_refs(eda)
    info={name:fields for _,(name,fields) in matrix_layers}
    copper=[name for _,(name,fields) in matrix_layers if fields.get("TYPE") in _COPPER and fields.get("CONTEXT")=="BOARD"]
    outer={"T":copper[0] if len(copper)>=2 else None,"B":copper[-1] if len(copper)>=2 else None}
    wanted=defaultdict(set);identity=Counter()
    for records in refs.values():
        for item in records:
            if item is None:continue
            _,layer,feat=item
            if layer>=len(layer_names):errors["FID_layer_out_of_range"]+=1;continue
            name=layer_names[layer];wanted[name].add(feat);identity[(name,feat)]+=1
    indexed={};layer_errors={}
    for name,indices in wanted.items():
        data=files.get(base+"layers/"+name+"/features")
        if name not in info or data is None:
            layer_errors[name]="missing_matrix_layer_or_features";continue
        try:indexed[name]=_feature_index(data,indices,default_units=default_units,allow_missing_count=default_units in {"MM","INCH"})
        except (ValueError,OverflowError) as exc:layer_errors[name]=str(exc)[:120]
    result=[];count=Counter();valid_pins=set()
    for pin in pin_report["matched"]:
        key=(pin["side"],pin["component_ordinal"],pin["toeprint_ordinal"],pin["net_index"],pin["subnet_index"])
        valid_pins.add(key);links=[];same_outer=[]
        for link in refs.get(key,[]):
            row={}
            if link is None:row["issue"]="invalid_fid_record"
            else:
                typ,li,fi=link
                row.update(fid_type=typ,layer_index=li,feature_index=fi)
                if li>=len(layer_names):row["issue"]="FID_layer_out_of_range"
                else:
                    name=layer_names[li];fields=info.get(name,{})
                    row.update(layer=name,layer_type=fields.get("TYPE",""),context=fields.get("CONTEXT",""),
                            layer_polarity=fields.get("POLARITY",""),source=base+"layers/"+name+"/features")
                    if name in layer_errors:row["issue"]="unverified_feature_sequence"
                    elif fi not in indexed.get(name,{}):row["issue"]="feature_index_out_of_range"
                    else:
                        row.update(indexed[name][fi])
                        if row.get("error"):row["issue"]=row["error"]
                        elif identity[(name,fi)]!=1:row["issue"]="nonunique_feature_reference"
                        elif fields.get("CONTEXT")!="BOARD":row["issue"]="not_board_context"
                        if (not row.get("issue") and row.get("kind")=="P" and typ=="C"
                                and fields.get("TYPE") in _COPPER and name==outer[pin["side"]]
                                and fields.get("POLARITY")=="POSITIVE" and row.get("feature_polarity")=="P"):
                            row["center_offset_mm"]=hypot(pin["x_mm"]-row["x_mm"],pin["y_mm"]-row["y_mm"])
                            same_outer.append(row)
            count["unresolved_links" if row.get("issue") else "linked_features"]+=1
            links.append(row)
        if not links:state="no_fid"
        elif any(r.get("issue") for r in links):state="unverified_link"
        elif not same_outer:state="no_global_outer_positive_flash"
        elif len(same_outer)!=1:state="multiple_global_outer_flashes"
        elif same_outer[0]["center_offset_mm"]<=_TOL:state="center_agrees"
        else:state="center_offset"
        count[state]+=1
        result.append(dict(pin,feature_state=state,feature_links=links))
    orphan=sum(len(v) for k,v in refs.items() if k not in valid_pins)
    if orphan:errors["FID_on_unmatched_design_pin"]+=orphan
    board.reported_odb_features=dict(source=base+"eda/data",source_fid_records=source_n,pins=result,
        counts=dict(count),issues=dict(errors),layer_errors=layer_errors,global_outer_layers=outer,
        center_comparison_tolerance_mm=_TOL,scope="source_feature_index_and_nominal_center_only")
    notes.add("ODB++ FID 仅定位源图元及名义中心，不证明剩余铜面、局部刚挠叠层或实际导通")


def evidence_rows(report):
    if not report:return []
    c=report["counts"]
    def row(status,desc):
        return (status,"ODB++ 引脚源图元定位",None,None,"",None,None,"",desc,"本地设计资料","","装配资料")
    out=[row("资料补充",f"源 FID {report['source_fid_records']} 条，按 LYR、物理图元序号关联 "
        f"{c.get('linked_features',0)} 条；全局外层正片铜闪与引脚名义中心一致 "
        f"{c.get('center_agrees',0)} 个（定位容差 0.002 mm）。"
        "不代表当地刚挠叠层、铜面接触、实际导通或焊接合格。")]
    rest=len(report["pins"])-c.get("center_agrees",0)
    if rest or report["issues"] or report["layer_errors"]:
        out.append(row("待补证据",f"其余 {rest} 个设计引脚：中心偏移 {c.get('center_offset',0)}，"
            f"无全局外层正片铜闪定位 {c.get('no_global_outer_positive_flash',0)}，"
            f"其余不确定 {rest-c.get('center_offset',0)-c.get('no_global_outer_positive_flash',0)}。"
            "允许局部刚挠叠层与偏置焊盘，需结合源叠层及完整几何，不自动判缺陷。"))
    return out
