"""Job loading, file recognition and layer presentation defaults."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .excellon import parse_excellon
from .gerber import classify_layer, parse_gerber
from .model import Board, Layer
from .macro_export import is_macro, macro_record
from .parameter_macro import parameter_macro_record

SUPPORTED_EXTENSIONS = {
    ".gbr", ".ger", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo",
    ".gtp", ".gbp", ".g1", ".g2", ".g3", ".g4", ".g5", ".g6", ".g7",
    ".gko", ".gm1", ".gml", ".outline", ".drl", ".xln", ".exc", ".drill",
    ".txt", ".rou", ".rout", ".pho", ".art",
}

LAYER_ORDER = {
    "顶层丝印": 0, "顶层钢网": 1, "顶层阻焊": 2, "顶层焊盘": 3, "顶层线路": 4,
    "内层线路": 5, "底层线路": 6, "底层焊盘": 7, "底层阻焊": 8, "底层钢网": 9,
    "底层丝印": 10, "钻孔": 11, "板框": 12, "其他": 13,
}

# Altium Designer 20 2D 模式默认层配色（Altium Standard 2D / Default.PCBSysColors）。
# RGB 来源：EDA365/百度文库流传的「PCB 编辑器标准二维视图默认板层颜色配置」表（双源一致）。
# 映射说明：焊盘层→Multi-Layer；钻孔→Pad Holes 系统色（AD 2D 中孔的显示色）；
# 板框→Mechanical 1；内层→MidLayer1 经典暗黄（流传表未列内层 RGB，取 Protel/Altium 传统值）。
LAYER_COLORS = {
    "顶层线路": "#ff0000", "内层线路": "#808000", "底层线路": "#0000ff",
    "顶层焊盘": "#c0c0c0", "底层焊盘": "#c0c0c0", "顶层阻焊": "#800080",
    "底层阻焊": "#ff00ff", "顶层丝印": "#ffff00", "底层丝印": "#808000",
    "顶层钢网": "#808080", "底层钢网": "#800000", "钻孔": "#009190",
    "板框": "#ff00ff", "其他": "#c0c0c0",
}
# AD20 system colour "Via Holes" (过孔) = 129,98,0 from the same default 2D table;
# drill hits classified as vias (see vias.py) use it so they differ from the
# teal "Pad Holes" used for through-hole / NPTH hits.
VIA_HOLE_COLOR = "#816200"

# Altium Designer 20 default layer names for presentation.
LAYER_AD_NAMES = {
    "顶层线路": "Top Layer", "底层线路": "Bottom Layer",
    "顶层丝印": "Top Overlay", "底层丝印": "Bottom Overlay",
    "顶层阻焊": "Top Solder", "底层阻焊": "Bottom Solder",
    "顶层钢网": "Top Paste", "底层钢网": "Bottom Paste",
    "顶层焊盘": "Top Pad", "底层焊盘": "Bottom Pad",
    "钻孔": "Drill Drawing", "板框": "Mechanical 1",
}


def assign_display_names(board: Board) -> None:
    """Map layers to AD20 default names; number mid layers, disambiguate duplicates."""
    used: set[str] = set()
    mid_index = 0
    for layer in board.layers:
        if layer.kind == "内层线路":
            mid_index += 1
            base = f"Mid Layer {layer.copper_level - 1 if layer.copper_level else mid_index}"
        elif layer.kind == "其他":
            # Rout files are mechanical toolpaths; show them as Mechanical 1 too.
            suffix = Path(layer.name).suffix.lower()
            base = "Mechanical 1" if suffix in {".rout", ".rou"} else layer.name
        else:
            base = LAYER_AD_NAMES.get(layer.kind, layer.name)
        name = base
        if name in used:
            name = f"{base} ({Path(layer.name).stem})"
        used.add(name)
        layer.display_name = name


# Extensionless JLC CAM exports: name is only a candidate; verify the
# repeated layer identity and Gerber signature in the original header.
JLC_CAM_BARE_ROLES = {
    "tl": "顶层线路", "bl": "底层线路", "to": "顶层丝印", "bo": "底层丝印",
    "ts": "顶层阻焊", "bs": "底层阻焊", "ko": "板框", "drl": "钻孔",
}


def is_jlc_cam_bare_name(path: Path) -> bool:
    return path.name.casefold() in JLC_CAM_BARE_ROLES


def _bare_cam_role(path: Path) -> str | None:
    if not is_jlc_cam_bare_name(path):
        return None
    try:
        with path.open("rb") as stream:
            head = stream.read(1536).lower()
    except OSError:
        return None
    code = path.name.casefold()
    if (re.search(rb"(?m)^g04[ \t]+--[ \t]+output software:[ \t]*jlccam(?:[ \t]|\*)", head)
            and re.search(rb"(?m)^g04[ \t]+--[ \t]+layer:[ \t]*" + code.encode("ascii") + rb"[ \t]*\*", head)
            and b"%fs" in head and (b"%momm*" in head or b"%moin*" in head)):
        return JLC_CAM_BARE_ROLES[code]
    return None


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTENSIONS or _bare_cam_role(path) is not None


GERBER_HINTS = ("%FSLA", "%FS", "%ADD", "%MOMM", "%MOIN", "G04", "D02", "D01", "D03")
EXCELLON_HINTS = ("M48", ";TYPE=PLATED", ";TYPE=NON_PLATED", "METRIC", "INCH", "G90", "G05", "M95")


def sniff_format(path: Path) -> str:
    """Distinguish Gerber-syntax from Excellon-syntax drills by content.

    Some CAD exports write drill data as plain Gerber flashes into a *.drl
    file, so the extension alone is not reliable.
    """
    try:
        head = path.read_text(encoding="utf-8-sig", errors="replace")[:4096].upper()
    except OSError:
        return "gerber"
    if "M48" in head or ";TYPE=" in head:
        return "excellon"
    if any(hint in head for hint in ("%FSLA", "%ADD", "%MOMM", "%MOIN", "G04")):
        return "gerber"
    if any(hint in head for hint in ("METRIC", "INCH", "G90", "M95")):
        return "excellon"
    return "gerber"


def _looks_binary(path: Path) -> bool:
    """EIA/RS-274 drill files are binary; they carry no readable commands."""
    try:
        head = path.read_bytes()[:2048]
    except OSError:
        return False
    if not head:
        return False
    if b"\x00" in head:
        return True
    printable = sum(1 for byte in head if 9 <= byte <= 13 or 32 <= byte <= 126)
    return printable / len(head) < 0.8


def _report_sim_profile(layers: list[Layer]) -> Layer | None:
    """Recognize a separate, report-declared Altium Profile for simulation only.

    .GM alone is not a fabrication role. The matching .EXTREP and the loaded
    same-stem .GKO envelope are both required before using this alternate layer.
    """
    candidates = []
    for layer in layers:
        path = layer.source
        if not path or path.suffix.lower() != ".gko" or layer.kind != "板框":
            continue
        try:
            matching = {}
            for entry in path.parent.iterdir():
                suffix = entry.suffix.lower()
                if suffix in {".gm", ".extrep"} and entry.stem.casefold() == path.stem.casefold():
                    if suffix in matching:
                        matching = {}
                        break
                    matching[suffix] = entry
            if set(matching) != {".gm", ".extrep"}:
                continue
            profile_path, report = matching[".gm"], matching[".extrep"]
            if any(not p.is_file() or p.is_symlink() or getattr(p, "is_junction", lambda: False)()
                   for p in (report, profile_path)):
                continue
            if not (0 < report.stat().st_size <= 256 << 10
                    and 0 < profile_path.stat().st_size <= 4 << 20):
                continue
            text = report.read_text(encoding="utf-8-sig", errors="replace")
            roles = re.findall(r"(?im)^[ \t]*\.GM[ \t]+([^\r\n]+)", text)
            if len(roles) != 1 or roles[0].strip().casefold() != "profile":
                continue
            profile = parse_gerber(profile_path)
            from .simulate import validate_reported_sim_profile
            if validate_reported_sim_profile(profile, layer):
                profile.kind = "板框"
                candidates.append(profile)
        except (OSError, ValueError, IndexError):
            continue
    return candidates[0] if len(candidates) == 1 else None


MACRO_REVIEW_ONLY = "包含自定义光圈：可预览，但拼板生产导出不支持保真写回该光圈"


def load_files(paths: list[str | Path]) -> Board:
    layers: list[Layer] = []
    failures: list[str] = []
    empty: list[str] = []
    empty_paste=[]
    empty_legend=[]
    binary: list[str] = []
    bare_cam = False
    for item in paths:
        path = Path(item)
        if not path.is_file():
            failures.append(f"{path.name}：文件不存在")
            continue
        if _looks_binary(path):
            binary.append(path.name)
            continue
        try:
            # Extension alone is unreliable: Altium writes ASCII drill data to
            # *.TXT, and Gerber-syntax drills to *.drl. Trust the content.
            use_excellon = sniff_format(path) == "excellon"
            layer = parse_excellon(path) if use_excellon else parse_gerber(path)
            role = _bare_cam_role(path)
            if role:
                bare_cam = True
                # Physical circular hits are present, but the Gerber drill
                # plot does not establish hole plating or layer span.
                if (role == "钻孔" and (not layer.flashes or layer.draws or layer.regions
                        or any(f.aperture.shape != "C" or f.polarity != "D" for f in layer.flashes))):
                    role = "其他"
                layer.kind = role
                if path.name.casefold() == "ko" and role == "板框":
                    layer.sim_route_context = "jlccam_bare_ko"
            # readme / 说明.txt 这类文件后缀也在支持列表里，解析后没有任何图元，
            # 不能当成图层显示（压缩包里尤其常见）。
            if layer.object_count:
                layers.append(layer)
            elif layer.explicit_empty_paste:
                empty_paste.append(layer)
            elif layer.explicit_empty_legend:
                empty_legend.append(layer)
            else:
                empty.append(path.name)
        except (OSError, ValueError, IndexError) as error:
            failures.append(f"{path.name}：{error}")
    # Keep legacy layer ordering when no physical number was declared; otherwise
    # preserve the copper stack in the existing inner-layer positions.
    numbered = sorted((l for l in layers if l.kind == "内层线路" and l.copper_level),
                      key=lambda l: l.copper_level)
    if numbered:
        ordered = iter(numbered)
        layers = [next(ordered) if l.kind == "内层线路" and l.copper_level else l for l in layers]
    board = Board(layers=layers, reported_sim_profile=_report_sim_profile(layers))
    for l in empty_paste:
        side="top" if l.file_function[1]=="top" else "bottom"
        if (sum(x.kind==l.kind for x in empty_paste)!=1
                or any(x.kind==l.kind for x in layers)):
            failures.append(f"{l.name}：同面钢网空/非空文件不唯一，需核对")
            continue
        board.explicit_empty_paste[side]=l.name
    for l in empty_legend:
        side="top" if l.file_function[1]=="top" else "bottom"
        if (sum(x.kind==l.kind for x in empty_legend)!=1
                or any(x.kind==l.kind for x in layers)):
            failures.append(f"{l.name}：同面丝印空/非空文件不唯一，需核对")
            continue
        board.explicit_empty_legend[side]=l.name
    component_layers=[l for l in layers if l.file_function[:1]==("component",)]
    sides=Counter(l.file_function[-1] for l in component_layers)
    unsafe_prefixes=("未解析图像变换","轴选择 AS","含 Gerber 步进重复 SR",
                     "未知层极性","引用了未定义的光圈","未选择光圈",
                     "Gerber 文件功能属性冲突","Gerber 文件极性属性冲突")
    raw=[c for l in component_layers if sides[l.file_function[-1]]==1
         and not any(w.startswith(unsafe_prefixes) for w in l.warnings)
         for c in l.x3_components]
    refs=Counter(c.refdes.casefold() for c in raw)
    board.components=[c for c in raw if refs[c.refdes.casefold()]==1]
    if board.components:
        board.centroid_source="Gerber X3: embedded placement"
    if component_layers:
        # Existing Gerber export does not preserve X3 attribute scopes.
        board.production_export_reason="包含 Gerber X3 组件数据；当前拼板导出无法保真写回组件属性"
        if any(n>1 for n in sides.values()) or len(raw)!=len(board.components):
            component_layers[0].warnings.append("X3 同面多份文件或重复位号，未自动采用歧义坐标")
    from .dfm_drill_report import associate_reports
    associate_reports(board)
    # A completely qualified native through-drill can be safely split by
    # explicit source plating AND purpose. Partial/conflicting metadata blocks.
    from .dfm_drill_report import plating
    from .panel_drills import split_native_through_drills
    if any(l.kind=="钻孔" and (l.file_function[:1]==("mixedplating",) or l.native_drill_function or
               any(plating(l,f) is None for f in l.flashes+l.draws)
               and bool(l.native_drill_plating)) and split_native_through_drills(board,l) is None for l in layers):
        board.production_export_reason="；".join(filter(None,(board.production_export_reason,
           "包含混合或冲突的原生钻孔镀性；当前拼板生产导出无法保真写回逐刀具属性")))
    from .dfm_pad_master import associate_pad_masters
    associate_pad_masters(board)
    from .dfm_design_rules import associate_design_rules
    associate_design_rules(board)
    from .gerber_job import associate_job
    associate_job(board)
    if any(w.startswith("槽孔坐标尾零复核") for layer in layers for w in layer.warnings):
        board.preview_only_reason = "锣槽原始坐标有异常，按同批槽长恢复后仅供预览；请取得确认后的钻孔文件"
    if any(any(is_macro(o.aperture) for o in l.draws)
           or any(is_macro(o.aperture) and not (macro_record(o.aperture) or parameter_macro_record(o.aperture)) for o in l.flashes)
           for l in layers):
        reason="包含不可保真写回的宏光圈，禁止拼板生产导出"
        board.production_export_reason="；".join(filter(None,(board.production_export_reason,reason)))
    if not board.preview_only_reason and any(
        any(is_macro(o.aperture) for o in layer.draws)
        or any(is_macro(o.aperture) and (not o.aperture.macro_geometry or (o.aperture.macro_parameters and not parameter_macro_record(o.aperture)))
               for o in layer.flashes)
        for layer in layers if layer.file_function[:1]!=("component",)
    ):
        board.preview_only_reason = MACRO_REVIEW_ONLY
    if (not board.preview_only_reason
            and any(is_macro(f.aperture) for layer in layers for f in layer.flashes)
            and (failures or binary or any(w.startswith((
                "未解析图像变换", "暂不支持的扩展命令", "轴选择 AS", "含 Gerber 步进重复 SR",
                "引用了未定义的光圈", "未选择光圈", "未知层极性"))
                for layer in layers for w in layer.warnings))):
        board.preview_only_reason = "自定义光圈所在工程含未解析命令或未读取文件，无法核对导出保真，仅供预览"
    if any(l.drill_depth in {"blind", "buried", "unknown"} for l in layers):
        reason = "含盲孔、埋孔或未确认钻孔跨度，拼板导出暂不能保真写回；仅供预览"
        board.preview_only_reason = "；".join(filter(None, (board.preview_only_reason, reason)))
    if bare_cam:
        cause = "无扩展名 CAM 图层仅供预览：原始孔镀层、深度和分板定义未确认"
        board.preview_only_reason = "；".join(filter(None, (board.preview_only_reason, cause)))
    if layers:
        board.name = paths[0] and Path(paths[0]).parent.name or "PCB 工程"
    notes = failures
    if binary:
        notes.append(f"已跳过 {len(binary)} 个二进制钻孔文件：{'、'.join(binary[:3])}")
    if empty:
        notes.append(f"已忽略 {len(empty)} 个无图元文件：{'、'.join(empty[:3])}")
    for layer in layers:
        if notes:
            layer.warnings.extend(notes)
    return board


def load_directory(path: str | Path) -> Board:
    directory = Path(path)
    if not directory.is_dir():
        raise NotADirectoryError(str(directory))
    from .odb_io import directory_board
    board = directory_board(directory)
    if board is not None:
        return board
    def recognized(folder: Path) -> list[Path]:
        return sorted(p for p in folder.iterdir()
                      if p.is_file() and not p.is_symlink() and is_supported(p))

    direct = recognized(directory)
    if direct:
        return load_files(direct)
    # Many delivery folders wrap one ready artwork set in a child folder.
    # Scan only shallow local regular directories, never recurse into archives,
    # and never merge two candidate board sets or guess between them.
    frontier = [directory]
    visited = 0
    for _ in range(2):
        children = []
        matches = []
        for folder in frontier:
            for p in folder.iterdir():
                if (not p.is_dir() or p.is_symlink()
                        or getattr(p, "is_junction", lambda: False)()):
                    continue
                visited += 1
                if visited > 64:
                    raise ValueError("子文件夹过多，请直接选择存放图层的工程文件夹")
                children.append(p)
                files = recognized(p)
                if files:
                    matches.append(files)
        if len(matches) > 1:
            raise ValueError("找到多个独立工程，请直接选择要打开的子文件夹")
        if matches:
            board = load_files(matches[0])
            if board.layers:
                board.name = directory.name
            return board
        frontier = children
        if not frontier:
            break
    return Board()
