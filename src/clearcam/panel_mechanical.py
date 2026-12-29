"""Explicitly incomplete mechanical engineering references, never CAM release."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .excellon import parse_excellon
from .gerber import parse_gerber
from .panelize import _mechanical_layers, write_excellon, write_gerber
from .panelplan import plan_panel

REFERENCE_FOLDER = "MECHANICAL_REFERENCE_ONLY"
_WARNING = """# 仅工程机械参考 · MECHANICAL REFERENCE ONLY · 不可投产

只含锣刀扫掠、保留外缘、工艺边范围、定位孔和邮票孔（如启用）。
不含原始电路图层、原钻槽、Mark 铜点或开窗，不能代替全层 CAM 文件。
外缘表示保留材料边界，锣刀轨迹已经包含外缘补偿，不得再按外缘重复切割。
刀心以折线记录，线宽为刀径。轨迹没有规定加工顺序、进退刀、深度或进给速度。
净距为工程复核阈值，必须另核对公差、桥强度、铜层、钻孔及板厂要求。
"""


def _evidence(layer):
    def xy(pt):
        return round(pt.x*1e6), round(pt.y*1e6)
    def pen(obj):
        return obj.aperture.shape, round(obj.aperture.size_x*1e6), obj.polarity
    def ring(contour):
        vertices = [xy(q) for q in contour]
        if vertices and vertices[-1] == vertices[0]:
            vertices.pop()
        return vertices
    return ([(*pen(o), xy(o.start), xy(o.end), o.arc) for o in layer.draws],
            [(*pen(o), xy(o.center)) for o in layer.flashes],
            [(o.polarity, [ring(c) for c in o.contours]) for o in layer.regions])


def export_mechanical_reference(board, params, directory):
    """Re-plan from the source, serialize only generated layers and read them back."""
    plan = plan_panel(board, params)
    if not plan.route_proof:
        raise ValueError(plan.export_block_reason or "当前无已验证的异形刀路，不能导出机械参考")
    root = Path(directory)
    destination = root / REFERENCE_FOLDER
    if destination.exists():
        raise FileExistsError("机械参考目录已存在，未覆盖。请选择新目录。")
    root.mkdir(parents=True, exist_ok=True)
    receipts = []
    with TemporaryDirectory(dir=root, prefix=".route-review-") as stage:
        stage = Path(stage)
        for layer in _mechanical_layers(plan):
            drill = layer.kind == "钻孔"
            path = stage / ("REFERENCE_ONLY_" + layer.name + (".drl" if drill else ".gbr"))
            if drill:
                levels = [source.copper_level for source in board.layers if source.copper_level]
                span = (1, max(levels)) if levels else None
                write_excellon(layer, path, generated_span=span)
                restored = parse_excellon(path)
                raw = path.read_text(encoding="ascii")
                if (restored.drill_span != span or restored.drill_plated is not False
                        or ";TYPE=NON_PLATED" not in raw.splitlines()
                        or not raw.rstrip().endswith("M30")):
                    raise ValueError("新增钻孔回读未确认 NPTH")
            else:
                write_gerber(layer, path, "Other,MechanicalReferenceOnly")
                restored = parse_gerber(path)
                if (restored.file_function != ("other", "mechanicalreferenceonly")
                        or not path.read_text(encoding="ascii").rstrip().endswith("M02*")):
                    raise ValueError(f"{path.name} 机械参考文件功能或结束标记回读不符，取消输出")
            if _evidence(layer) != _evidence(restored) or restored.warnings:
                raise ValueError(f"{path.name} 机械参考回读不符，取消输出")
            receipts.append(dict(name=path.name, sha256=sha256(path.read_bytes()).hexdigest(),
                                 readback_objects=restored.object_count))
        report = dict(reference_only=True, production_release=False,
                      full_export_block=plan.export_block_reason,
                      params=asdict(params), checks=plan.route_proof.measures,
                      lanes=[asdict(lane) for lane in plan.bridge_lanes],
                      rails=plan.rails, panel=plan.panel, files=receipts,
                      postal_holes=len(plan.bites), tooling_holes=len(plan.tooling))
        (stage/"REVIEW_ONLY.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                        allow_nan=False)+"\n", encoding="utf-8")
        (stage/"README_NOT_FOR_PRODUCTION.md").write_text(
            _WARNING + "\n" + plan.export_block_reason + "\n", encoding="utf-8-sig")
        destination.mkdir()
        for path in stage.iterdir():
            path.rename(destination/path.name)
    return destination
