"""Bounded same-directory Gerber Job declaration, never physical acceptance.
Ucamco Gerber Job Format 2020.08, GeneralSpecs mm, FilesAttributes."""
import hashlib
import json
import math
from pathlib import Path
from .dfm_nominal import nominal_contours

_MAX=1<<20
_COPPER={"顶层线路","底层线路","内层线路"}


def _pairs(items):
    d={}
    for k,v in items:
        if k in d:raise ValueError("重复 Job JSON 字段")
        d[k]=v
    return d


def _num(v,upper):
    return float(v) if type(v) in (int,float) and math.isfinite(v) and 0<v<=upper else None


def _text(v,n=160):
    return v if isinstance(v,str) and len(v)<=n and v.isprintable() else ""


def _basename(name):
    return (isinstance(name,str) and 0<len(name)<=240 and name not in {".",".."}
            and name.isprintable() and not any(ch in name for ch in '/\\:<>"|?*')
            and not name.endswith(("."," ")))


def _role(v):
    if not isinstance(v,str) or len(v)>160:return ()
    return tuple(x.strip().casefold() for x in v.split(","))


def _size(board):
    outline=nominal_contours(board)
    if not outline:return None
    loops,_,closure=outline
    if closure[0] or not loops:return None
    q=[p for ring in loops for p in ring]
    if not q:return None
    xs=[x for x,y in q];ys=[y for x,y in q]
    center=[max(xs)-min(xs),max(ys)-min(ys)]
    profiles=[l for l in board.layers if l.kind=="板框"]
    explicit=[l for l in profiles if l.file_function[:1]==("profile",)]
    chosen=[board.confirmed_dfm_profile] if board.confirmed_dfm_profile else explicit or profiles
    stroke=None
    if len(chosen)==1 and chosen[0].draws and all(
        d.aperture.shape=="C" and d.aperture.is_round and d.aperture.size_x>0
        and not d.aperture.hole and not d.aperture.macro_geometry and d.polarity=="D"
        for d in chosen[0].draws
    ):
        widths={d.aperture.size_x for d in chosen[0].draws}
        if len(widths)==1:
            width=next(iter(widths))
            stroke=[x+width for x in center]
    return center,stroke


def parse_job(data,board):
    if len(data)>_MAX:raise ValueError("Job 文件超限")
    try:
        job=json.loads(data.decode("utf-8-sig"),object_pairs_hook=_pairs,
                       parse_constant=lambda v:(_ for _ in ()).throw(ValueError("无效 JSON 常量")))
    except (UnicodeError,RecursionError,TypeError) as e:raise ValueError("Job JSON 无效") from e
    if not isinstance(job,dict):raise ValueError("Job 不是 JSON 对象")
    general=job.get("GeneralSpecs");files=job.get("FilesAttributes")
    if not isinstance(general,dict) or not isinstance(files,list) or not 1<=len(files)<=256:
        raise ValueError("Job 缺 GeneralSpecs / FilesAttributes")
    declared={}
    for row in files:
        if not isinstance(row,dict) or not _basename(row.get("Path")):
            raise ValueError("Job 文件清单含不安全路径或无效记录")
        key=row["Path"].casefold()
        if key in declared:raise ValueError("Job 文件清单重复")
        role=_role(row.get("FileFunction"))
        polarity=_text(row.get("FilePolarity"),16).casefold()
        declared[key]=(role,polarity)
    copper=[l for l in board.layers if l.kind in _COPPER]
    declared_cu={name:(role,pol) for name,(role,pol) in declared.items() if role[:1]==("copper",)}
    layer_count=general.get("LayerNumber")
    if type(layer_count) is not int or not 1<=layer_count<=64:
        raise ValueError("Job 铜层数未明确")
    if len(copper)!=layer_count or len(declared_cu)!=layer_count:
        raise ValueError("Job 铜层数与当前加载铜层不一致")
    actual={}
    for l in copper:
        key=Path(l.source).name.casefold() if l.source else Path(l.name).name.casefold()
        if key in actual:raise ValueError("加载层文件重名")
        actual[key]=l
    if set(actual)!=set(declared_cu):
        raise ValueError("Job 铜层文件清单与当前加载不一致")
    levels=set()
    for key,l in actual.items():
        role,pol=declared_cu[key]
        if len(role)<3 or role[:3]!=l.file_function[:3] or type(l.copper_level) is not int:
            raise ValueError("Job 与源Gerber铜层属性不一致")
        if pol not in ("positive","negative") or (l.file_polarity and l.file_polarity!=pol):
            raise ValueError("Job 与源Gerber铜面极性冲突")
        if l.copper_level in levels:raise ValueError("Job 铜层重复")
        levels.add(l.copper_level)
    if levels!=set(range(1,layer_count+1)):
        raise ValueError("Job 与加载叠层不一致")
    # Do not open the manifest's paths; compare only existing selected layer names.
    loaded={Path(l.source).name.casefold() if l.source else Path(l.name).name.casefold() for l in board.layers}
    unloaded=sorted(set(declared)-loaded)
    thickness=_num(general.get("BoardThickness"),100)
    size=general.get("Size")
    dimensions=[_num(size.get(k),100000) for k in ("X","Y")] if isinstance(size,dict) else None
    if dimensions and any(v is None for v in dimensions):dimensions=None
    measured,stroke=_size(board) or (None,None)
    if dimensions is None or measured is None:size_state="未提供或无法严格测量"
    elif all(abs(a-b)<=.01 for a,b in zip(dimensions,measured)):size_state="一致"
    elif stroke and all(abs(a-b)<=.01 for a,b in zip(dimensions,stroke)):
        size_state="绘制外廓一致（含统一线宽）"
    else:size_state="不一致"
    stack=job.get("MaterialStackup")
    materials=[];cu_thickness=[]
    if isinstance(stack,list) and len(stack)<=256:
        for row in stack:
            if not isinstance(row,dict):continue
            typ=_text(row.get("Type"),40)
            if typ=="Copper":cu_thickness.append(_num(row.get("Thickness"),10))
            if typ=="Dielectric":materials.append(_text(row.get("Material"),80) or None)
    # Copper stack list needs exactly the declared copper count.
    stack_complete=len(cu_thickness)==layer_count and all(x is not None for x in cu_thickness)
    dielectrics=materials if materials else []
    rev=general.get("ProjectId") if isinstance(general.get("ProjectId"),dict) else {}
    revision=_text(rev.get("Revision"),80)
    if not revision or "?" in revision or revision.casefold() in {"unknown","none"}:revision=""
    finish=_text(general.get("Finish"),120)
    if finish.casefold() in {"none","unknown",""}:finish=""
    return dict(project=_text(rev.get("Name")),revision=revision,layers=layer_count,
                board_thickness_mm=thickness,declared_size_mm=dimensions,profile_size_mm=measured,profile_stroke_envelope_mm=stroke,
                size_state=size_state,manifest_copper_files=sorted(actual),manifest_other_not_loaded=unloaded,
                copper_thickness_mm=cu_thickness if stack_complete else [],
                dielectric_materials=dielectrics,finish=finish,
                scope="same_export_design_declaration_not_actual_manufacture")


def associate_job(board):
    copper=[l for l in board.layers if l.kind in _COPPER]
    if not copper or not all(l.source for l in copper):return
    dirs={Path(l.source).parent for l in copper}
    if len(dirs)!=1:return
    folder=next(iter(dirs))
    try:
        choices=[p for p in folder.iterdir() if p.suffix.casefold()==".gbrjob" and p.is_file()
                 and not p.is_symlink() and not getattr(p,"is_junction",lambda:False)()]
    except OSError:return
    if len(choices)>16:return
    accepted=[];errors=[]
    for p in choices:
        try:
            if not 0<p.stat().st_size<=_MAX:continue
            data=p.read_bytes()
            report=parse_job(data,board);report["file"]=p.name
            report["source_sha256"]=hashlib.sha256(data).hexdigest()
            # Check presence only, never dereference manifest paths.
            sibling_names={x.name.casefold() for x in folder.iterdir() if x.is_file() and not x.is_symlink()}
            report["manifest_missing_files"]=[x for x in report["manifest_other_not_loaded"] if x not in sibling_names]
            accepted.append(report)
        except (OSError,ValueError,OverflowError,RecursionError,TypeError) as e:
            errors.append(str(e)[:100])
    if len(accepted)==1:board.reported_job=accepted[0]
    elif choices:
        board.reported_job=dict(scope="unassociated",issues=errors if errors else ["多个同层 Job 文件，不能自动关联"])


def job_text(report):
    if not report:return ""
    if report.get("scope")=="unassociated":return "Gerber Job 未采用："+ "；".join(report.get("issues",[])[:3])
    thick=report["board_thickness_mm"]
    cu=" / ".join(f"{x:g}" for x in report["copper_thickness_mm"]) or "未明确"
    mat=" / ".join(str(x or "未明确") for x in report["dielectric_materials"]) or "未明确"
    return (f"Job声明：{report['file']}；{report['layers']} 铜层；板厚 "
            + (f"{thick:g} mm" if thick is not None else "未明确")
            + f"；铜厚 mm {cu}；介质 {mat}；版本 {report['revision'] or '未明确'}；"
            f"表面处理 {report['finish'] or '未明确'}；板框尺寸核对 {report['size_state']}。"
            f"Job尺寸 {report['declared_size_mm']} mm；板框中心线 {report['profile_size_mm']} mm。"
            "设计声明，不是实际生产检验，未自动填写工艺事实。")


def adoption_thickness(report):
    if not report or report.get("scope")!="same_export_design_declaration_not_actual_manufacture":
        return None
    v=report["board_thickness_mm"]
    if v is None or not 0<v<=20 or abs(round(v,3)-v)>1e-10 or report["size_state"] not in ("一致","绘制外廓一致（含统一线宽）") or report.get("manifest_missing_files"):return None
    return v
