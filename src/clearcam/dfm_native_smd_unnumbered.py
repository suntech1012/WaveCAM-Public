"""Narrow nominal SMD attribute proof for explicit unnumbered CAD lands.

The general Gerber/CAD identity and copper geometry APIs remain unchanged.
This is not a pin/net, drill geometry or physical assembly acceptance proof.
"""
from dataclasses import replace
from collections import Counter
from hashlib import sha256
from math import dist
from pathlib import Path

from .gerber import GerberParser
from .dfm_company import Result
from .dfm_mask_bridge import fingerprint
from .dfm_kicad_cad import _tree,_fields,_one,_footprint,_position,_number,read_kicad,design_smd_inventory


class _BlankPinParser(GerberParser):
    """Retain exact blank .P provenance only for this private reparse."""
    def __init__(self):
        super().__init__()
        self.blank_ref=""
    def _extended(self,block):
        body=block.strip("%").replace("\n","")
        upper=body.upper()
        if upper.startswith("TO.P,"):
            self.blank_ref=""
            fields=body.split(",")
            if (len(fields)==3 and self._valid_attribute(fields[1])
                    and fields[2]==""):
                self.blank_ref=fields[1]
        elif upper in ("TD","TD.P"):
            self.blank_ref=""
        super()._extended(block)
    def _flash(self,point):
        f=super()._flash(point)
        if (self.blank_ref and not f.component_ref and not f.pin_number
                and self.sr is None and self.polarity=="D"
                and (not self.component_ref or self.component_ref==self.blank_ref)):
            return replace(f,component_ref=self.blank_ref)
        return f


def _non_smd_exclusion(node):
    """Only positively exclude known no-pad artwork or explicit through-hole scope."""
    from .dfm_bom import REF
    pads=_fields(node,"pad")
    attr=_one(node,"attr",False) or ["attr"]
    attrs=set(attr[1:])
    if not pads:
        if not {"exclude_from_pos_files","exclude_from_bom"}<=attrs:return None
        # This raw footprint is artwork with only non-copper graphics.
        allowed={"layer","tedit","tstamp","uuid","at","descr","tags","attr","property","fp_text","fp_poly",
                 "fp_line","fp_rect","fp_circle","fp_arc","fp_curve"}
        for child in node[2:]:
            if not isinstance(child,list) or not child or child[0] not in allowed:return None
            if child[0].startswith("fp_"):
                layer=_one(child,"layer",False)
                if not layer or len(layer)!=2 or layer[1] not in {"F.SilkS","B.SilkS","F.Fab","B.Fab","F.CrtYd","B.CrtYd"}:return None
        return "non-pad artwork"
    if "through_hole" not in attrs or "smd" in attrs:return None
    refs=[x[2] for x in _fields(node,"property") if len(x)>2 and x[1]=="Reference"]
    refs += [x[2] for x in _fields(node,"fp_text") if len(x)>2 and x[1]=="reference"]
    if not refs or len(set(refs))!=1 or not REF.fullmatch(refs[0]):return None
    _position(_one(node,"at"))
    face=_one(node,"layer")
    if len(face)!=2 or face[1] not in {"F.Cu","B.Cu"}:return None
    zero=0
    for pad in pads:
        if len(pad)<4 or pad[2] not in {"thru_hole","np_thru_hole"}:return None
        _position(_one(pad,"at"))
        ls=_one(pad,"layers")
        if not set(ls[1:])&{"*.Cu","F&B.Cu"} or not set(ls[1:])<={"*.Cu","F&B.Cu","*.Mask","F.Mask","B.Mask"}:return None
        drill=_one(pad,"drill")
        if len(drill)!=2 or _number(drill[1])<=0:return None
        size=_one(pad,"size")
        if len(size)!=3:return None
        dims=[_number(size[1]),_number(size[2])]
        if min(dims)<=0:
            net=_one(pad,"net",False)
            if not (dims==[0.,0.] and pad[1]=="" and pad[2]=="np_thru_hole" and pad[3]=="circle"
                    and (net is None or len(net)>=2 and net[1]=="0")):return None
            zero+=1
    # Only explain demonstrated zero-land NPTH parse issue; other failures remain.
    if zero:return "explicit through-hole footprint with zero-land NPTH "+refs[0]
    return None


def _cad_scope(snapshot,inventory):
    binding=inventory["npth_inventory"]
    path=Path(binding["cad_file"])
    key=fingerprint(snapshot.board)
    if not key or key!=binding["board_key"] or not path.is_file() or path.stat().st_size>12*1024*1024:return None
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=binding["cad_sha"]:return None
    cad=read_kicad(path)
    if cad["duplicate_refs"]:return None
    tree=_tree(raw.decode("utf-8-sig"))
    if sha256(path.read_bytes()).hexdigest()!=binding["cad_sha"]:return None
    exclusions=[]
    for node in _fields(tree,"footprint"):
        try:_footprint(node)
        except (ValueError,OverflowError) as exc:
            reason=_non_smd_exclusion(node)
            if not reason:return None
            if ((str(exc)=="missing or ambiguous footprint reference" and reason=="non-pad artwork")
                    or (str(exc)=="invalid CAD pad size" and reason.startswith("explicit through-hole"))):
                exclusions.append(reason)
            else:return None
    if len(exclusions)!=len(cad["issues"]):return None
    for origin in ((0.,0.),cad["aux_origin"]):
        if origin is None:continue
        base=design_smd_inventory(cad,origin,True)
        if all(base[k]==inventory.get(k) for k in ("enabled","complete","records","paste_only","issues")):
            # Remove only the specific raw non-target parse issues from a new
            # rule-local inventory. Do NOT alter original CAD or inventory.
            scoped=design_smd_inventory(dict(cad,issues=[]),origin,True)
            if scoped["complete"] and scoped["records"]==base["records"]:
                return scoped,exclusions
    return None


def prove_unnumbered_smd(snapshot,inventory,a):
    from .dfm_native_smd import _positive_flash_inventory,_role
    if not inventory or not inventory.get("enabled") or snapshot.board.preview_only_reason:return None
    blank=[r for r in a["records"] if r.get("pin")=="" and r["state"]=="unmatched"]
    if not blank or a["verified"]+len(blank)!=a["total"] or a["extra_smd"]!=len(blank):return None
    if any(not r.get("ref") or r.get("drill_present") is not False or r.get("side") not in ("top","bottom") for r in blank):return None
    try:
        scope=_cad_scope(snapshot,inventory)
        if not scope:return None
        scoped,exclusions=scope
        candidates=[]
        for side in ("top","bottom"):
            g=snapshot.face(side,"线路")
            if not _positive_flash_inventory(g,side):return None
            l=g.layer
            raw=l.source.read_text(encoding="utf-8-sig")
            alternate=_BlankPinParser().parse(raw,l.source.name,l.source)
            if len(alternate.flashes)!=len(l.flashes):return None
            for orig,alt in zip(l.flashes,alternate.flashes,strict=True):
                if orig==alt:continue
                if (orig.component_ref or orig.pin_number or not alt.component_ref or alt.pin_number
                        or replace(alt,component_ref="")!=orig):return None
                if _role(orig)=="SMDPAD":
                    candidates.append((side,alt))
                elif _role(orig) in {"BGAPAD","HEATSINKPAD","TESTPAD"}:
                    return None
        if len(candidates)!=len(blank):return None
        used=set()
        for r in blank:
            same_cad=[q for q in scoped["records"] if q["side"]==r["side"] and dist(q["xy"],r["xy"])<=.002]
            if len(same_cad)!=1:return None
            original_at=[f for f in snapshot.face(r["side"],"线路").layer.flashes
                         if _role(f) in {"SMDPAD","BGAPAD","HEATSINKPAD","TESTPAD"}
                         and dist((f.center.x,f.center.y),r["xy"])<=.002]
            if len(original_at)!=1:return None
            hits=[i for i,(side,f) in enumerate(candidates) if side==r["side"] and f.component_ref==r["ref"]
                  and f.polarity=="D" and dist((f.center.x,f.center.y),r["xy"])<=.002]
            all_at=[i for i,(side,f) in enumerate(candidates) if side==r["side"]
                    and dist((f.center.x,f.center.y),r["xy"])<=.002]
            if len(hits)!=1 or all_at!=hits or hits[0] in used:return None
            used.add(hits[0])
        if len(used)!=len(candidates):return None
        return dict(total=a["total"],numbered=a["verified"],blank=len(blank),exclusions=exclusions)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,ArithmeticError,OverflowError):
        return None
