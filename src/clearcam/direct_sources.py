"""Public reader seam for the pinned, isolated SOP three-source importer."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import _extract_zip, _project_dir
from .panelplan import measure_profile
from .project import load_directory
from .viewer3d_geometry import _source_drill_evidence, job_thickness


def connect_wavecam():
    # This is the loaded application. Never search sibling checkouts.
    return None


def read_cam(folder):
    return load_directory(folder)


def geometry_summary(board):
    from ._sop.sop_public_import_adapter import geometry_summary as public_summary
    return public_summary(board)


def inventory(paths, sources, opts):
    """Rebuild each product snapshot. No prior board, meshes or CAM filename hints."""
    from ._sop.sop_public_import_adapter import inventory as public_inventory
    from ._sop.generic_import import FRAME
    gerber = paths["gerber"]
    if gerber.suffix.lower() != ".zip":
        raise ValueError("请使用单板 Gerber ZIP")
    with TemporaryDirectory(prefix="wavecam-intake-") as folder:
        root = Path(folder)
        _extract_zip(gerber, root)
        board, report = public_inventory(dict(paths, gerber=_project_dir(root)), sources, opts)
        revisions = {str(v).strip() for row in report["rows"].values()
                     for entry in [row.get("bom") or {}, *row["cpl_records"]]
                     if (v := entry.get("revision"))}
        if report["job_revision"]:
            revisions.add(report["job_revision"].strip())
        if len(revisions) > 1:
            raise ValueError("三源版本声明不一致")
        t = job_thickness(board)
        if t is None:
            raise ValueError("三源匹配需要同版 Gerber Job 的板厚、层叠及板框证据")
        profile = measure_profile(board)
        if board.preview_only_reason or profile.export_block_reason or not profile.contours:
            raise ValueError("未核验单板轮廓或仅限预览")
        geometry = report["geometry"]
        ids = {pr for layer in geometry["raw_file_attributes"] for pr in layer["project_id"]}
        if len(ids)>1 or not any(f.component_ref and f.pin_number for l in board.layers
                                if l.kind in {"顶层线路","底层线路"} for f in l.flashes):
            raise ValueError("项目声明冲突或原始外层缺少 X2 引脚归属")
        tools = {}
        for layer in board.layers:
            if layer.kind=="钻孔":
                by_code, default = _source_drill_evidence(layer,t.layers)
                tools[layer.name] = {str(f.aperture.code):by_code.get(f.aperture.code,default)
                                     for f in layer.flashes}
        geometry.update(drill_tools=tools, job_sha256=t.sha256, nominal_mm=t.value,
                        verified_outline=True, preview_only=False, evidence_scope="WaveCAM / Job + X2")
        confirmed = (opts["same_revision"] is True and opts["frame"]==FRAME
                     and opts["gerber_scope"]==opts["cpl_scope"]=="single")
        report["scope_confirmed_by_operator"] = confirmed
        report["source_audit"]["confirmed_scope"] = confirmed
        return board,report
