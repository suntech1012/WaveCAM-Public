"""Use SOP's original dual BRep cut/common gate for single, plated DIP arrays."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from .direct_step import mesh_step
from .viewer3d_assembly import need


class ThroughHoles:
    def __init__(self, product, sop, gerber, solid):
        from ._sop import dip
        from ._sop.sop_gerber_anchor_bridge import normalize_product
        from ._sop.sop_model_registry import digest
        normalized = normalize_product(product, sop["upstream_product_sha256"])
        need(digest(normalized) == sop["normalized_sha256"], "插件来源有变")
        self.physical = dip.anchors.physical_evidence(normalized["layers"])
        self.members = {}
        with ZipFile(BytesIO(gerber)) as archive:
            for role, kind in ((".gtl","顶层线路"), (".gbl","底层线路"), (".drl","钻孔")):
                layer = dip._only((l for l in product.board.layers if l.kind == kind), "插件图层不唯一")
                entry = dip._only((n for n in archive.namelist() if Path(n).name == layer.name),
                                  "缺插件原始图层")
                self.members[role] = (entry, archive.read(entry))
        self.drills, slots = dip._round_drills(self.members[".drl"][1], self.physical)
        need(len(self.drills)+slots == solid["through_count"], "原钻孔槽数量不一致")
        self.frame = sop["analysis"]["numeric_frame"]
        self.thickness = solid["thickness"]

    def bind(self, ref, row, cp, best, footprint, step):
        from ._sop import dip
        info = dip.auto._package(footprint, best["footprint"], "DIP")
        pattern = best["pattern"]
        need(info["models"] == {best["path"]:True} and not info["pad_issue"]
             and pattern["pattern_verified"] and best["tier"] in {"DECLARED_FOOTPRINT","EXACT_STANDARD"},
             "插件需唯一的原始封装、完整两面图案和零偏移 STEP")
        ids = row["position"]["drill_ids"]
        evidence = dict(site_count=len(ids),site_ids=[[s] for s in ids],
                        observation=row["position"]["observation"])
        holes = dip._holes(ref, evidence, self.physical, self.members, self.drills)
        fit = dict(rotation_deg=pattern["angle_deg"],translation_mm=pattern["origin_mm"])
        pose = dip._pose_from_evidence(dict(frame=self.frame), evidence, cp, fit, holes, self.thickness)
        geometry = {}

        def inspect(shape):
            geometry.update(dip.inspect_geometry(dip.occ.Shape(shape), footprint, info["pads"],
                                                 pose, holes, self.thickness))
            need(dip._passed(geometry), "插件名义孔或缩孔扫掠未通过")

        pin = best["source_sha256"]
        asset, _, dims = mesh_step(step,Path(best["path"]).stem,pin,inspect_dip=inspect)
        matrix = pose["step_local_to_board"]
        vertices = [dip._transform(matrix,v) for v in asset["vertices"]]
        tris = [[color,[vertices[i] for i in ids]] for color, ids in asset["faces"]]
        model = dict(ref=ref,side=pose["side"],triangles=tris,source_sha256=pin,production_approved=False)
        proof = dict(side=pose["side"],xy=pose["anchor_xy_mm"],angle=pose["angle_deg"],matrix=matrix,
                     pin1_xy_mm=pattern["pin1_xy_mm"], contacts=len(holes), sweep=geometry,
                     step_envelope_mm=dims, colors=sorted({x[0] for x in tris}))
        return model, proof
