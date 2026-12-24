"""Local Altium PCBdoc preview through the documented KiCad 10+ CLI."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .archive import ArchiveError, _system_decoder_env
from .project import is_supported, load_files

_CFB = bytes.fromhex("d0 cf 11 e0 a1 b1 1a e1")
_OUTLINE = "板框"
_COPPER = {"顶层线路", "底层线路", "内层线路"}
_PREVIEW = "PcbDoc 来自 KiCad 转换，仅供查看、测量和拼板预览；请用 Altium 原生 Gerber 与钻孔文件做制造导出。"
_EXTRA = ("Edge.Cuts","F.Mask","B.Mask","F.SilkS","B.SilkS","F.Silkscreen","B.Silkscreen","F.Paste","B.Paste")
_LAYER_ROW = re.compile(r'^\s*\(\d+\s+"([^"\r\n]+)"\s+[^\s()]+', re.M)
_INNER = re.compile(r'In\d+\.Cu\Z')


class PcbDocError(ArchiveError):
    """PCB import cannot safely produce the expected layer preview."""


def is_pcbdoc(path: str | Path) -> bool:
    return Path(path).suffix.casefold() == ".pcbdoc"


def _find_cli() -> Path:
    explicit = os.environ.get("CLEARCAM_KICAD_CLI")
    name = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
    if explicit:
        path = Path(explicit)
        if not path.is_absolute() or path.name.casefold() != name or not path.is_file():
            raise PcbDocError("CLEARCAM_KICAD_CLI 必须指向已安装的 KiCad 命令行程序。")
        return path.resolve()
    roots = set()
    if os.name == "nt":
        for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if os.environ.get(key):
                base = Path(os.environ[key])
                roots.add(base / "KiCad")
                if key == "LOCALAPPDATA":
                    roots.add(base / "Programs" / "KiCad")
        candidates = []
        for root in roots:
            candidates.extend(root.glob("*/bin/kicad-cli.exe"))
            candidates.append(root / "bin" / name)
        def version(p):
            m=re.match(r"(\d+)(?:\.(\d+))?", p.parent.parent.name)
            return tuple(int(x or 0) for x in m.groups()) if m else (0,0)
        for p in sorted(candidates, key=version, reverse=True):
            if p.is_file():
                return p.resolve()
    else:
        p = shutil.which(name)
        if p:
            return Path(p).resolve()
    raise PcbDocError("未找到 KiCad 10 或更新版本。PcbDoc 预览需要本机 KiCad；Gerber / ZIP / RAR 仍可照常打开。")


def _run(exe: Path, args: list[str], root: Path, step: str, timeout: int) -> str:
    with _system_decoder_env() as base:
        env = dict(os.environ if base is None else base)
        env["KICAD_CONFIG_HOME"] = str(root / "settings")
        try:
            child = subprocess.Popen([str(exe), *args], cwd=root, env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except OSError as error:
            raise PcbDocError(f"无法启动 KiCad 命令行程序：{error}") from error
    with child:
        try:
            out, _ = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            child.kill()
            child.communicate()
            raise PcbDocError(f"{step}超时。请检查 PcbDoc 文件，或先在 Altium 中导出 Gerber。") from error
    output = out.decode("utf-8", errors="replace")
    if child.returncode:
        lines = [s.strip() for s in output.splitlines() if s.strip()]
        detail = "；".join(lines[-4:])[:800]
        raise PcbDocError(f"{step}失败（KiCad 返回 {child.returncode}）。{detail}")
    return output


def _plot_layers(native: Path) -> list[str]:
    # Scan only the board layer table, not the footprint and routing payload.
    with native.open("r", encoding="utf-8-sig", errors="strict") as file:
        prefix = file.read(192*1024)
    table = re.search(r'(?m)^\s*\(layers\s*\r?\n(.*?)(?m:^\s*\)\s*$)',
                      prefix, re.S)
    names = list(dict.fromkeys(_LAYER_ROW.findall(table[1] if table else "")))
    layers = [n for n in names if n in ("F.Cu","B.Cu") or _INNER.fullmatch(n) or n in _EXTRA]
    if "Edge.Cuts" not in layers or not {"F.Cu","B.Cu"}.intersection(layers):
        raise PcbDocError("转换后的板框或铜层表不完整，未打开不可靠的预览。")
    return layers


def _warnings(report: Path, console: str) -> list[str]:
    lines = [line.strip() for line in console.splitlines()
             if re.search(r"warning|not supported|not mapped|skip|unsupported", line, re.I)]
    if report.is_file() and report.stat().st_size <= 4*1024*1024:
        try:
            data = json.loads(report.read_text(encoding="utf-8-sig",errors="replace"))
        except (ValueError,OSError):
            lines.append("KiCad 导入报告无法完整读取；请用原生制造文件核对。")
        else:
            def visit(item):
                if isinstance(item, list):
                    for value in item:
                        visit(value)
                elif isinstance(item, dict):
                    sev = str(item.get("severity",item.get("level",item.get("type",""))))
                    msg = item.get("message", item.get("text"))
                    if isinstance(msg,str) and ("warn" in sev.lower() or "error" in sev.lower()):
                        lines.append(msg)
                    for value in item.values():
                        if isinstance(value,(list,dict)):
                            visit(value)
            visit(data)
    return list(dict.fromkeys(" ".join(line.split())[:220] for line in lines if line))[:8]


def _load_plots(out: Path):
    files = [p for p in sorted(out.iterdir()) if p.is_file() and
             (is_supported(p) or re.fullmatch(r"\.g\d+", p.suffix.lower()))]
    board = load_files(files)
    pairs = {
        "Soldermask": ("顶层阻焊", "底层阻焊"),
        "Legend": ("顶层丝印", "底层丝印"),
        "Paste": ("顶层钢网", "底层钢网"),
    }
    for layer in board.layers:
        if layer.source is None or layer.kind == "钻孔":
            continue
        with layer.source.open("rb") as f:
            head = f.read(32768).decode("ascii",errors="ignore")
        match = re.search(r"%TF\.FileFunction,([^*%]+)\*", head, re.I)
        if not match:
            if re.fullmatch(r"\.g\d+", layer.source.suffix.lower()):
                layer.kind = "内层线路"
            continue
        words = match[1].split(",")
        if words[0] == "Profile":
            layer.kind = _OUTLINE
        elif words[0] == "Copper":
            if "Top" in words:
                layer.kind = "顶层线路"
            elif "Bot" in words:
                layer.kind = "底层线路"
            elif "Inr" in words:
                layer.kind = "内层线路"
        elif words[0] in pairs and words[-1] in {"Top","Bot"}:
            layer.kind = pairs[words[0]][words[-1] == "Bot"]
    return board


def load_pcbdoc(path: str | Path):
    archive = Path(path).resolve()
    if not is_pcbdoc(archive) or not archive.is_file():
        raise PcbDocError("请选择存在的 Altium .PcbDoc 文件。")
    size = archive.stat().st_size
    if not 8 <= size <= 256 * 1024 * 1024:
        raise PcbDocError("PcbDoc 文件为空或超过 256 MB 的预览限制。")
    with archive.open("rb") as file:
        if file.read(8) != _CFB:
            raise PcbDocError("当前仅支持 Altium 二进制 PcbDoc。ASCII 版请在 Altium 中另存为二进制，或导出 Gerber。")
    exe = _find_cli()
    with tempfile.TemporaryDirectory(prefix="clearcam_altium_") as temporary:
        root = Path(temporary).resolve()
        version = _run(exe,["version"],root,"检查 KiCad 版本",12)
        if not re.search(r'(?m)^\s*(?:KiCad[\s-]+)?(?:1\d|[2-9]\d)\.\d+',version,re.I):
            raise PcbDocError("PcbDoc 预览需要支持 pcb import 的 KiCad 10 或更新版本。")
        source=root/"input.PcbDoc"; native=root/"pcb.kicad_pcb"; report=root/"import.json"
        out=root/"layers"; out.mkdir()
        shutil.copyfile(archive,source)
        console = _run(exe,["pcb","import","--format","altium","--report-format","json",
                     "--report-file",str(report),"--output",str(native),str(source)],root,"导入 PcbDoc",90)
        if not native.is_file():
            raise PcbDocError("KiCad 未生成可读取的 PCB 文件。")
        layers = _plot_layers(native)
        output_dir = str(out) + os.sep
        _run(exe,["pcb","export","gerbers","--layers",",".join(layers),
                  "--disable-aperture-macros","--no-netlist","--output",output_dir,
                  str(native)],root,"生成预览图层",90)
        # Both export commands use the same absolute board origin, in mm.
        _run(exe,["pcb","export","drill","--format","excellon","--drill-origin","absolute",
                  "--excellon-units","mm","--excellon-zeros-format","decimal",
                  "--excellon-separate-th","--output",output_dir,str(native)],root,"生成钻孔图层",45)
        board = _load_plots(out)
        kinds = {layer.kind for layer in board.layers}
        if _OUTLINE not in kinds or not kinds.intersection(_COPPER):
            raise PcbDocError("转换结果缺少可显示的板框或铜层，未打开不完整的预览。")
        warnings = [_PREVIEW, *_warnings(report,console)]
        box = next((layer.bounds for layer in board.layers if layer.kind == _OUTLINE),None)
        if box is not None:
            outside = sum(not (box.left - .05 <= f.center.x <= box.right + .05 and
                               box.bottom - .05 <= f.center.y <= box.top + .05)
                          for layer in board.layers if layer.kind == "钻孔" for f in layer.flashes)
            if outside:
                warnings.append(f"有 {outside} 个孔中心超出板框范围，请核对板框和钻孔原点。")
    board.name = archive.stem + " [PcbDoc 预览]"
    board.preview_only_reason = _PREVIEW
    for layer in board.layers:
        layer.source = archive
    board.layers[0].warnings.extend(warnings)
    return board
