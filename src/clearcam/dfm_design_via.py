"""Table 22 design pre-screen. No manufacturing or inspection facts are set.

XNC 2021-11 §§2.3, 3.4 describes a nominal end diameter. Here we accept
only a checked KiCad metric subset and independently require the native
design diameter itself. File extension alone carries no such semantics.
"""
from copy import copy
from decimal import Decimal, InvalidOperation
import json
from math import dist, isfinite
from pathlib import Path
import re

from .dfm_company import CANDIDATE, Result
from .dfm_drill_report import native_via_inventory, plating, review_copper
from .dfm_kicad_cad import _fields, _footprint, _global, _number, _one, _position
from .dfm_cad_pad_envelope import bound_design
from .dfm_nominal import serious_warnings
from .dfm_npth_source import _copper_scope, _source_role
from .gerber_job import adoption_thickness, associate_job
from .native_drill import apply_native_drill

# At most 0.5 um rounding per coordinate on the supported 0.001 mm grid.
# The positional allowance never applies to diameters or table boundaries.
_XY = .0005 + 1e-10
_HIT = re.compile(r"X([+-]?\d+\.\d+)Y([+-]?\d+\.\d+)")
_SLOT = re.compile(_HIT.pattern + r"G85" + _HIT.pattern)


class _EvidenceError(ValueError):
    pass


def _require(ok, reason):
    if not ok:
        raise _EvidenceError(reason)


def _job(board, inv):
    report = board.reported_job
    thickness = adoption_thickness(report)
    _require(thickness and inv.get("via_job_sha") == report.get("source_sha256")
             and inv.get("via_job_sha"), "缺同版 Job 板厚、清单或板框核对")
    current = copy(board)
    current.reported_job = None
    associate_job(current)
    _require(current.reported_job == report, "Job 或其清单已变更")
    copper = review_copper(board)
    _require(_copper_scope(copper) and len(copper) == report["layers"]
             and all(not serious_warnings(l) and l.object_count and not l.negative for l in copper),
             "铜层叠层不完整")
    folder = Path(copper[0].source).parent
    jobs = [p for p in folder.iterdir() if p.suffix.lower() == ".gbrjob"]
    _require(len(jobs) == 1 and jobs[0].name == report["file"], "Job 来源不唯一")
    job = json.loads(jobs[0].read_text(encoding="utf-8-sig"))
    gen = job["Header"]["GenerationSoftware"]
    _require(gen["Vendor"].lower() == "kicad" and gen["Application"].lower() == "pcbnew"
             and gen["Version"], "Job 生成来源不明确")
    # An explicit Gerber identifier must not contradict the Job. A blank
    # revision (including rev?) cannot replace the user's same-export audit.
    project = job["GeneralSpecs"].get("ProjectId", {})
    for layer in copper:
        with Path(layer.source).open("rb") as stream:
            prefix = stream.read(65536).decode("utf-8-sig", errors="replace")
        for raw in re.findall(r"%TF\.ProjectId,([^*]*)\*%", prefix, re.I):
            fields = raw.split(",")
            _require(len(fields) == 3 and all(value == project.get(key) for key, value in
                     zip(("Name", "GUID", "Revision"), fields)), "铜层工程标识与 Job 不一致")
    return thickness, folder, gen["Version"]


def _cad_holes(root, origin):
    # Account for component and non-plated holes as well: a missing drill
    # file or a relabelled tool cannot shrink the via population.
    for v in _fields(root, "via"):
        _require(not any(isinstance(x, str) for x in v[1:])
                 and _one(v, "layers")[1:] == ["F.Cu", "B.Cu"]
                 and len(_one(v, "at")) == 3 and len(_one(v, "drill")) == 2,
                 "非明确通孔或过孔定义不完整")
        x, y, _ = _position(_one(v, "at"))
        yield (x-origin[0], origin[1]-y), _number(_one(v, "drill")[1]), "via", None
    for node in _fields(root, "footprint"):
        fp = _footprint(node)
        for raw,pad in zip(_fields(node,"pad"),fp["pads"]):
            if pad["kind"] in ("smd", "connect"):
                _require(not pad["drill_present"], "表贴焊盘含未核实孔")
                continue
            kind = {"thru_hole": "component", "np_thru_hole": "npth"}[pad["kind"]]
            _require(kind == "npth" or "*.Cu" in pad["layers"], "跨层待核")
            xy=_global(fp,pad,origin)
            if "round_drill_mm" in pad:
                yield xy,pad["round_drill_mm"],kind,None
                continue
            # Only centered top-side, cardinal-angle native oval drill is in
            # this proof domain. No offset, mirrored bottom, free routing or
            # arbitrary pad shape inference. KiCad G85 uses tool minor and two
            # centerline endpoints separated by major minus minor.
            spec=_one(raw,"drill")
            _require(len(spec)==4 and spec[1]=="oval" and fp["side"]=="top", "不支持偏移/背面或未知槽孔")
            w,h=(_number(q) for q in spec[2:]);a=pad["rotation_raw"]%360
            _require(0<min(w,h)<max(w,h)<100 and a in (0,90,180,270),"槽孔长宽或板坐标方向不明确")
            minor,major=sorted((w,h));half=(major-minor)/2
            horizontal=(w>h) != (a in (90,270))
            dx,dy=(half,0.) if horizontal else (0.,half)
            ends=tuple(sorted(((xy[0]-dx,xy[1]-dy),(xy[0]+dx,xy[1]+dy))))
            yield xy,minor,kind,ends


def _source_holes(layer, levels, version):
    _require(layer.native_drill_dialect in ("kicad_single", "kicad_mixed")
             and (layer.flashes or layer.draws) and not layer.regions
             and not layer.negative and not serious_warnings(layer), "原生圆钻覆盖不完整")
    raw = Path(layer.source).read_text(encoding="utf-8-sig")
    original = copy(layer)
    original.warnings = []
    original.native_drill_dialect = ""
    original.native_drill_function = {}
    original.native_drill_plating = {}
    apply_native_drill(original, raw)
    _require(not original.warnings and original.native_drill_dialect == layer.native_drill_dialect
             and original.native_drill_function == layer.native_drill_function
             and original.native_drill_plating == layer.native_drill_plating, "原生刀具用途已变更")
    lines = [s.strip() for s in raw.splitlines() if s.strip()]
    end = lines.index("%")
    header = lines[:end]
    generators = [s.split(",")[1:] for s in header if "TF.GENERATIONSOFTWARE," in s.upper()]
    _require(len(generators) == 1 and [s.lower() for s in generators[0]] == ["kicad", "pcbnew", version.lower()],
             "钻孔与 Job 生成来源不一致")
    commands = [s for s in header if not s.startswith(";")]
    _require(commands[:3] == ["M48", "FMAT,2", "METRIC"] and lines[end+1:end+3] == ["G90", "G05"]
             and lines[-1] == "M30", "仅支持明确公制绝对坐标的完整 KiCad 圆钻")
    tools = {}
    for line in commands[3:]:
        m = re.fullmatch(r"T(\d{1,5})C(\d+\.\d+)", line)
        _require(m and int(m[1]) not in tools and 0 < float(m[2]) < 100, "刀具定义异常")
        tools[int(m[1])] = float(m[2])
    # Reconcile the actual command stream; an unknown tool selection must
    # not silently inherit the last selected tool in the display parser.
    index = 0; slot_index=0
    code = None; need_reset=False
    for line in lines[end+3:-1]:
        if need_reset:
            _require(line=="G05", "G85 后源钻孔模式未明确恢复")
            need_reset=False;continue
        if re.fullmatch(r"T\d{1,5}", line):
            code = int(line[1:])
            _require(code in tools, "刀号未声明")
            continue
        slot=_SLOT.fullmatch(line)
        if slot:
            _require(code in tools and slot_index<len(layer.draws),"源G85未声明刀号或槽数不符")
            obj=layer.draws[slot_index];slot_index+=1;need_reset=True
            a=(float(slot[1]),float(slot[2]));b=(float(slot[3]),float(slot[4]))
            ends=tuple(sorted((a,b)))
            _require(a!=b and obj.start!=obj.end and not obj.arc and obj.center is None
                     and ends==tuple(sorted(((obj.start.x,obj.start.y),(obj.end.x,obj.end.y)))),"G85 源中心线与解析不一致")
            _require(layer.native_drill_function.get(code)=="component", "过孔不能当作槽孔")
            xy=((a[0]+b[0])/2,(a[1]+b[1])/2)
        else:
            m = _HIT.fullmatch(line)
            _require(m and code in tools and index < len(layer.flashes), "源钻孔命令不完整")
            obj = layer.flashes[index];index+=1
            xy = (obj.center.x, obj.center.y);ends=None
            _require(xy==(float(m[1]),float(m[2])),"源圆孔与解析坐标不一致")
        if ends is not None:
            # The generic NPTH producer only accepts all-slot layers. Here
            # the actual G85 command and parsed draw have been reconciled,
            # so permit explicitly typed component slots in a mixed layer.
            v=plating(layer,obj);f=layer.file_function
            role_ok=(type(v) is bool and layer.native_drill_plating.get(code) is v
                     and layer.native_drill_function.get(code)=="component"
                     and layer.drill_depth=="through" and layer.drill_span==(1,levels)
                     and (f==("mixedplating","1",str(levels)) or
                          f[:4]==(("plated" if v else "nonplated"),"1",str(levels),("pth" if v else "npth"))))
        else:role_ok=_source_role(layer,obj,levels)
        _require(obj.aperture.code==code and obj.aperture.size_x==tools[code]
                 and obj.polarity=="D" and role_ok
                 and obj.aperture.is_round and not obj.aperture.hole and not obj.aperture.macro_geometry
                 and not obj.aperture.macro_name and not obj.aperture.macro_parameters,
                 "刀具、镀性、跨度或几何不一致")
        kind = layer.native_drill_function.get(code)
        _require(kind in ("component", "via"), "孔用途未知")
        yield xy,tools[code],kind if plating(layer,obj) else "npth",ends
    _require(not need_reset and index==len(layer.flashes) and slot_index==len(layer.draws),"源钻孔数量或槽结束状态不一致")


def _verify_manual(facts, ev, report, holes):
    _require(not ev.get("conflict") and not ev.get("stale"), "补充资料冲突或已失效")
    for field in ("board_revision", "cad_workbook_revision"):
        if field in ev:
            _require(report["revision"] and ev[field] == report["revision"], "手工版本与 Job 无法核对")
    for values in (ev, ev.get("process", {}), {"thickness_mm": facts.thickness_mm},
                   *({key: value} for key, value in facts.process)):
        for key in ("thickness_mm", "board_thickness_mm", "finished_thickness_mm"):
            if key in values and values[key] != "":
                _require(Decimal(str(values[key])) == Decimal(str(report["board_thickness_mm"])),
                         "手工板厚与 Job 冲突")
    seen = set()
    for row in ev.get("holes", []):
        pos = tuple(row["xy"])
        _require(pos in holes and pos not in seen, "手工孔表无法唯一关联")
        seen.add(pos)
        d, kind, ends = holes[pos]
        _require(row.get("role") == {"component": "dip", "via": "via", "npth": "npth"}[kind],
                 "手工孔用途冲突或未明")
        if "plated" in row:
            _require(row["plated"] is (kind != "npth"), "手工孔镀性冲突")
        for key in ("diameter_mm", "drill_mm", "finished_diameter_mm"):
            if key in row:
                _require(row[key] == d, "手工孔径冲突")
        if "finished_size" in row:
            expected=(d,d) if ends is None else (d,dist(*ends)+d)
            _require(len(row["finished_size"])==2 and all(abs(a-b)<=1e-9 for a,b in zip(sorted(row["finished_size"]),expected)), "手工孔径与设计孔径不一致")
        if "shape" in row:
            _require(row["shape"]==("circle" if ends is None else "slot"),"手工孔形不一致")
    if ev.get("coverage", {}).get("holes"):
        _require(len(seen) == len(holes), "手工孔表声明全量但数量不符")


def prove_design_holes(board, inv, facts, ev):
    _require(inv.get("enabled") is True and inv.get("complete") is True, "同版 CAD 绑定不完整")
    root, origin = bound_design(board, inv)
    thickness, folder, version = _job(board, inv)
    _require(_number(_one(_one(root, "general"), "thickness")[1]) == thickness, "CAD 与 Job 板厚不一致")
    native = native_via_inventory(board)
    layers = [l for l in board.layers if l.kind == "钻孔"]
    _require(native and native["complete"] and all(Path(l.source).parent == folder for l in layers)
             and {Path(l.source) for l in layers} == {p for p in folder.iterdir() if p.suffix.lower() == ".drl"},
             "原生钻孔文件或孔用途未全覆盖")
    source = [row for l in layers for row in _source_holes(l, board.reported_job["layers"], version)]
    expected = list(_cad_holes(root, origin))
    _require(0 < len(source) == len(expected) and len(source) ** 2 <= 1_000_000,
             "原生设计与源钻孔数量不一致或超出预算")
    matched = {}
    max_shift = 0.
    for xy,diameter,kind,ends in expected:
        hits=[r for r in source if abs(xy[0]-r[0][0])<=_XY and abs(xy[1]-r[0][1])<=_XY]
        _require(len(hits)==1 and hits[0][0] not in matched and hits[0][1:3]==(diameter,kind)
                 and isfinite(diameter) and diameter>0 and (ends is None)==(hits[0][3] is None),"孔位、孔径、孔形或用途未逐一匹配")
        pos=hits[0][0];raw_ends=hits[0][3]
        if ends is not None:
            _require(all(abs(a-b)<=_XY for p,q in zip(ends,raw_ends) for a,b in zip(p,q)),"原生G85槽端点/长短轴与CAD不匹配")
            max_shift=max(max_shift,*(dist(a,b) for a,b in zip(ends,raw_ends)))
        matched[pos]=(diameter,kind,raw_ends)
        max_shift=max(max_shift,dist(pos,xy))
    _verify_manual(facts,ev,board.reported_job,matched)
    vias=[(d,pos) for pos,(d,kind,ends) in matched.items() if kind=="via" and ends is None]
    _require(len(vias)==len(native["vias"])>0,"过孔范围不一致")
    d,pos=min(vias)
    return dict(thickness=thickness,via_count=len(vias),component=native["component"],npth=native["npth"],
                slots=sum(ends is not None for _,_,ends in matched.values()),total=len(matched),min_mm=d,xy=pos,max_shift_mm=max_shift,generator=version)


def design_via_result(board, inv, facts, evidence, table, prior):
    if not inv.get("via_job_sha") or "all_pad_source" not in inv:
        return prior
    try:
        proof = prove_design_holes(board, inv, facts, evidence)
        t = proof["thickness"]
        tiers = [v for key, v in table.items() if Decimal(key) == Decimal(str(t))]
        _require(len(tiers) == 1 and type(tiers[0]) in (float, int)
                 and isfinite(tiers[0]) and tiers[0] > 0, "表22无唯一已配置板厚档")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, InvalidOperation, ArithmeticError) as exc:
        why = str(exc) if isinstance(exc, _EvidenceError) else "资料缺失、已变更或不一致"
        # A conflicting manual confirmation cannot override this failed binding.
        state = CANDIDATE if prior.status == CANDIDATE else "已实测·待补证据" if prior.measured else "待补证据"
        return Result(state, f"表22设计预筛未闭环，{why}。请复核同版 CAD、钻孔、Job 和手工声明。",
                      prior.xy, prior.measured, prior.limit)
    d, limit = proof["min_mm"], tiers[0]
    value = f"{d:.5f}" if float(f"{d:.5f}") == d else str(d)
    note = (f"仅名义设计预筛。同版 CAD 与 KiCad 原生钻孔逐孔核对 {proof['total']}/{proof['total']}，"
            f"ViaDrill {proof['via_count']}、镀通元件孔 {proof['component']}、非镀孔 {proof['npth']}（其中独立验证 G85 直线槽 {proof['slots']} 个，未混入过孔） ；"
            f"Job 与 CAD 板厚 {t:g} mm，表22 ≥{limit:g} mm，最小设计过孔 Ø{value} mm。"
            "未计入实物公差，镀后成品孔检验独立进行。")
    return Result("规则判定符合" if d >= limit else "规则判定不符合", note, proof["xy"],
                  f"设计 Ø{value} mm", f"表22 ≥{limit:g} mm")
