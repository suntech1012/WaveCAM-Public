"""Source-bound native CAD paste intent; no manufacturing-population assumptions."""
from collections import defaultdict
from math import dist
import re
from shapely import Point,union_all
from shapely.errors import GEOSException
from .dfm_cad_pad_envelope import bound_design
from .dfm_kicad_cad import _fields,_footprint,_global
from .dfm_focus import Snapshot
from .dfm_direct_geometry import DirectCheck,PASS,FAIL,UNKNOWN
from .dfm_legend_pad import _trust,_role
from .dfm_native_smd import _positive_flash_inventory
from .dfm_mark_direct import source_circle
from .model import Flash
from .copper import _shape

TITLES=("钢网 · CAD明确需浆铜焊盘与露铜开孔关联",
        "钢网 · CAD明确无Paste的测试点无名义锡膏覆盖")
def row(i,s,v,d):return DirectCheck(TITLES[i],s,v,d)
def unknown(reason):return [row(i,UNKNOWN,"—",reason) for i in range(2)]
ROLES={"SMDPAD","BGAPAD","HEATSINKPAD","TESTPAD","CONNECTORPAD"}

def intent_review(board,inv=None,evidence=None):
    ev=evidence or {}
    if (not inv or inv.get("enabled") is not True or not board.layers
        or board.preview_only_reason or ev.get("stale") or ev.get("conflict")):
        return unknown("缺已确认同版原生CAD或制造图层")
    try:
        rev=(board.reported_job or {}).get("revision")
        if rev and any(ev.get(k,rev)!=rev for k in ("board_revision","cad_workbook_revision")):
            return unknown("CAD/制造资料版本冲突")
        root,origin=bound_design(board,inv)
        parts=[_footprint(x) for x in _fields(root,"footprint")]
        if len({c["ref"] for c in parts})!=len(parts):return unknown("CAD位号重复")
        expected=[[],[]];excluded=[0,0,0]
        for c in parts:
            side=c["side"]
            if side not in ("top","bottom"):raise ValueError("无明确CAD面别")
            cu="F.Cu" if side=="top" else "B.Cu"
            pa="F.Paste" if side=="top" else "B.Paste"
            tp=bool(re.fullmatch(r"TP[0-9]+",c["ref"],re.I) and
                    re.match(r"^TestPoint(?:$|[_-])",c["footprint"].rsplit(":",1)[-1],re.I))
            for p in c["pads"]:
                layers=set(p["layers"])
                if p["kind"]!="smd" or p["drill_present"]:continue
                copper_layers=layers&{"F.Cu","B.Cu"}
                paste_layers=layers&{"F.Paste","B.Paste"}
                if (copper_layers and copper_layers!={cu}) or (paste_layers and paste_layers!={pa}) or "*.Cu" in layers:
                    excluded[1]+=1;continue
                if pa in layers and not copper_layers:excluded[0]+=1;continue
                if cu not in layers:continue
                if "dnp" in c["attributes"]:
                    excluded[2]+=1;continue
                rec=(side,c["ref"],p["pin"],_global(c,p,origin),p)
                if pa in layers:expected[0].append(rec)
                elif tp and len(c["pads"])==1 and not layers&{"F.Paste","B.Paste"}:expected[1].append(rec)
        if sum(map(len,expected))>20000:return unknown("CAD焊盘数量超限")
        s=Snapshot(board); lookup=defaultdict(list); surfaces={}
        for side in ("top","bottom"):
            cu,ma,pa=(s.face(side,k) for k in ("线路","阻焊","钢网"))
            trusted=_trust(cu,side,"copper","positive") or _positive_flash_inventory(cu,side)
            if trusted:
                for g,o in cu.shapes:
                    if isinstance(o,Flash) and o.polarity=="D" and _role(o) in ROLES and g.covers(Point(o.center.x,o.center.y)):
                        lookup[(side,o.component_ref,o.pin_number)].append((g,o))
            pgeom=union_all([g for g,_ in pa.shapes]) if _trust(pa,side,"paste","positive") else None
            if pa.layer is None and side in board.explicit_empty_paste:pgeom=union_all([])
            mgeom=union_all([g for g,_ in ma.shapes]) if _trust(ma,side,"soldermask","negative") else None
            guard=max(.0001,2*(cu.approximation_mm+ma.approximation_mm+pa.approximation_mm)+.002001)
            preserve=(guard,pgeom,mgeom)
            if pgeom is not None:
                preserve+=(pgeom.buffer(-guard),pgeom.buffer(guard))
                if mgeom is not None:preserve+=(mgeom.buffer(-guard),mgeom.buffer(guard))
                else:preserve+=(None,None)
            else:preserve+=(None,None,None,None)
            surfaces[side]=preserve
        rows=[]
        for i,items in enumerate(expected):
            ok=0;bad=[];pending=[];used=set()
            for side,ref,pin,pt,p in items:
                label=f"{side} {ref}:{pin or '?'} ({pt[0]:.5f},{pt[1]:.5f})"
                hits=[(g,o) for g,o in lookup.get((side,ref,pin),[]) if pin
                      and dist((o.center.x,o.center.y),pt)<=.002 and g.equals(_shape(o).surface())]
                if len(hits)!=1:pending.append(label);continue
                g,o=hits[0];key=(side,o.component_ref,o.pin_number,o.center.x,o.center.y)
                if key in used:pending.append(label);continue
                used.add(key)
                if i==1 and p["shape"]=="circle":
                    if not source_circle(g,o,(o.center.x,o.center.y)) or max(abs(d-o.aperture.size_x) for d in p["size_mm"])>.002:
                        pending.append(label);continue
                guard,pg,mg,pl,pu,ml,mu=surfaces[side]
                if pg is None:pending.append(label);continue
                # Conservative source-geometry witness, never a inferred pad/window
                # one-to-one mapping. Split apertures are naturally unioned.
                lo=g.buffer(-guard);hi=g.buffer(guard)
                paste_contact=lo.intersection(pl).area
                paste_possible=hi.intersection(pu).area
                if i==0:
                    if paste_possible<=1e-9:bad.append(label+" 无名义锡膏交叠")
                    elif mg is None:pending.append(label)
                    elif lo.intersection(pl).intersection(ml).area>1e-9:ok+=1
                    elif hi.intersection(pu).intersection(mu).area<=1e-9:bad.append(label+" 无名义露铜锡膏交叠")
                    else:pending.append(label)
                elif paste_contact>1e-9:bad.append(label+" 出现名义锡膏交叠")
                elif paste_possible<=1e-9:ok+=1
                else:pending.append(label)
            n=len(items)
            # Unsupported side-layers exclude whole positive-scope PASS; no
            # automatic claim for actual fitted population or unnumbered pads.
            status=FAIL if bad else PASS if n and ok==n and not excluded[1] else UNKNOWN
            measured=f"{ok}/{n} 符合；{len(bad)} 异常；{len(pending)} 待证据"
            if i==0:
                detail=f"CAD明确含同面Paste与Cu、非DNP的SMD设计对象。仅锡膏图元排除{excluded[0]}、歧义层{excluded[1]}、DNP设计焊盘{excluded[2]}；不包含仅锡膏图元、实际装配状态、开孔面积比或完整锡膏生产工艺。"
            else:detail="CAD明确TestPoint封装+TP位号、单同面SMD铜焊盘、无Paste属性；仅核名义铜面不受锡膏开口覆盖，非探针可达性或人为工艺例外。"
            if bad:detail+=" 首个异常："+bad[0]
            if pending:detail+=" 首个未确认："+pending[0]
            rows.append(row(i,status,measured,detail))
        return rows
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError,GEOSException):
        return unknown("原生CAD绑定或开孔几何证据无法完整核查")
