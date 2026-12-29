"""Gerber X2 + confirmed same-revision BOM nominal two-land symmetry.

No CAD anchor/population confirmation, no electrical or physical lead fit.
Independent source pad identity, verified part library and complete scope required.
"""
from collections import defaultdict,Counter
from shapely.errors import GEOSException
from .dfm_t21_scope import _file
from .dfm_t21_parts import verified_parts
from .dfm_bom import read_bom
from .dfm_mask_bridge import fingerprint
from .dfm_native_smd import _positive_flash_inventory
from .dfm_native_via_envelope import role
from .dfm_t21_symmetry import _pair
from .dfm_company import Result,PENDING,CANDIDATE

_PART_ROLES={"SMDPAD","BGAPAD","COMPONENTPAD","CONNECTORPAD","HEATSINKPAD","TESTPAD","CASTELLATEDPAD"}

def analyze(snapshot,bom_path,parts_path=None):
    """Return a version-bound candidate, requiring a separate same-revision confirmation."""
    try:
        board=snapshot.board
        key=fingerprint(board)
        if not key or board.preview_only_reason:return None
        if (board.reported_job or {}).get("size_state")=="不一致":return None
        bindings=[_file(bom_path)]
        if parts_path is not None:bindings.append(_file(parts_path))
        bom=read_bom(bom_path);lib=verified_parts(parts_path)
        if not bom.index or bom.issues or bom.duplicate_refs or bom.dnp:return None
        src=defaultdict(list)
        for side in ("top","bottom"):
            g=snapshot.face(side,"线路")
            if not _positive_flash_inventory(g,side):return None
            for f in g.layer.flashes:
                r=role(f)
                if r=="VIAPAD" and not f.component_ref and not f.pin_number:continue
                if r not in _PART_ROLES or not f.component_ref or not f.pin_number:return None
                src[f.component_ref].append((side,f,r))
        if set(src)!=set(bom.index):return None
        rows=[]
        for ref in sorted(src):
            items=src[ref]
            sku=bom.skus.get(ref)
            if sku in ("","-"):sku=None
            supplier=lib.get(sku);code=bom.materials.get(ref)
            internal=lib.get("material:"+code) if code else None
            if supplier and internal and any(supplier[k]!=internal[k] for k in ("mpn","nominal_package","scope")):return None
            if internal and sku and not supplier:return None
            material=supplier or internal
            if material and ref in bom.mpns and bom.mpns[ref]!=material["mpn"]:return None
            pins={f.pin_number for _,f,_ in items}
            if len(pins)>2:
                if material and material["scope"]=="small_two_terminal":return None
                rows.append(dict(ref=ref,scope="multi_pin"));continue
            if not material or len(pins)!=2:return None
            if material["scope"]=="larger":
                rows.append(dict(ref=ref,scope="larger"));continue
            if (len(items)!=2 or pins!={"1","2"} or items[0][0]!=items[1][0]
                    or any(r!="SMDPAD" or f.polarity!="D" or f.aperture.hole for _,f,r in items)):return None
            side,a,_=next(q for q in items if q[1].pin_number=="1")
            _,b,_=next(q for q in items if q[1].pin_number=="2")
            if a.center==b.center:return None
            rows.append(dict(ref=ref,scope="small_two_terminal",side=side,sku=sku,part=material,
                             symmetric=_pair(a,b),xy=(a.center.x,a.center.y)))
        if not any(r["scope"]=="small_two_terminal" for r in rows):return None
        if any(_file(path)!=[path,digest] for path,digest in bindings) or fingerprint(board)!=key:return None
        return dict(board_key=key,files=bindings,rows=rows)
    except (ValueError,ArithmeticError,OSError,TypeError,KeyError,AttributeError,IndexError,GEOSException):
        return None


def result(snapshot,proof,evidence,declared):
    pending=Result(PENDING,"同版BOM/源Gerber两端焊盘证据失效、缺失或存在冲突，请重新核对。")
    if (not snapshot or not proof or not proof.get("confirmed") or declared is False
            or evidence.get("stale") or evidence.get("conflict") or evidence.get("components") or evidence.get("smd_pads")):
        return pending
    try:
        if fingerprint(snapshot.board)!=proof["board_key"] or any(_file(path)!=[path,digest] for path,digest in proof["files"]):return pending
        rows=proof["rows"];counts=Counter(r["scope"] for r in rows)
        small=[r for r in rows if r["scope"]=="small_two_terminal"]
        if not small:return pending
        failed=[r for r in small if not r["symmetric"]]
        note=(f"同版BOM与Gerber X2明确源位号完整一致 {len(rows)}/{len(rows)}；"
              f"源明确多引脚排除 {counts['multi_pin']} 个，已核验较大规格排除 {counts['larger']} 个。"
              f"已核验0603及以下两端器件 {len(small)} 个，"
              "按同侧源闪焊盘两端中点180°逐一核对全部正曝光图元及半径。"
              "仅核对名义铜焊盘几何对称；无CAD/坐标，不确认封装基准中心、实际装配及制造公差。")
        if failed:
            return Result(CANDIDATE,note+f" {failed[0]['ref']} 等 {len(failed)} 对未能证明对称。",
                          failed[0]["xy"],f"{len(failed)}/{len(small)} 对待复核","名义焊盘对称")
        return Result("规则判定符合",note,small[0]["xy"],f"{len(small)}/{len(small)} 对","名义焊盘对称")
    except (OSError,ValueError,ArithmeticError,TypeError,KeyError,AttributeError):return pending
