"""Offline three-source review. Preserve SOP's evidence and exchange boundaries."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .direct_contacts import Contacts, candidates, pad_shapes
from .direct_step import mesh_step
from .direct_rc import Pending, prepare as prepare_rc
from .direct_ux import NamedPending, prepare_named
from .viewer3d_assembly import bind_reference, ensure_current_board, need, MAX_TRIANGLES
from .viewer3d_geometry import board_geometry, job_thickness


def _profiles(root):
    from ._sop.sop_model_library_service import PRIMARY, Profile
    from ._sop.generic_import import _plain
    base = _plain(root)
    need(base.is_dir(), "请选择本机 SOP 模型库目录")
    full = base/"kicad-10.0.4-full"
    signed = base/"kicad-10.0.4-arch-official"/"extracted"/"usr"/"share"/"kicad"/"3dmodels"
    return [Profile(name, PRIMARY.index_path, PRIMARY.index_sha256, fp, step)
            for name, fp, step in (("SOP", full/"footprints", signed),
                                   ("KiCad", base/"footprints", base/"3dmodels"),
                                   ("KiCad-full", full/"footprints", full/"3dmodels"))
            if not any(p.is_symlink() or getattr(p,"is_junction",lambda:False)()
                       for loc in (fp,step) for p in (loc,*loc.parents))]


def _checked(path, pin):
    from ._sop.sop_universal_model_match import checked
    from ._sop.generic_import import _plain
    _plain(path)
    return checked(path.parent, path.name, pin["sha256"], 128 << 20, pin["bytes"])


def _board(source, payload, geometry):
    solid = payload["board"]
    t = job_thickness(source)
    need(t and t.sha256 == geometry["job_sha256"] == solid["nominal_thickness_evidence"]["sha256"]
         and t.value == geometry["nominal_mm"] == solid["thickness"]
         and solid["thickness_declared"] is True and not source.preview_only_reason
         and len(solid["polygons"]) == 1 and solid["through_count"] > 0,
         "当前裸板缺少同版单板 Job 板厚、外框或钻孔证据")
    need(board_geometry(source,t) == solid, "当前板体与原始钻孔槽或板框不一致")
    return solid


@dataclass(frozen=True)
class Review:
    evidence: dict
    _paths: dict
    _cache: tuple
    _package: bytes
    _rc: Pending | None = None
    _named: NamedPending | None = None

    def bind(self, source, payload, *, confirmed_rc=(), confirmed_named=()):
        """Check all live pins again after human review, then use the normal reader."""
        from ._sop.sop_universal_model_match import checked
        if confirmed_rc:
            need(self._rc is not None, "无可选的 R/C 静态参考")
        if confirmed_named:
            need(self._named is not None,"无可确认的封装静态参考")
        if self._package or self.evidence["accepted"] or not (confirmed_rc or confirmed_named):
            need(self._package and sha256(self._package).hexdigest() == self.evidence["exchange_sha256"],
                 "无可显示的静态参考或临时包已改变")
        for key, path in self._paths.items():
            data = _checked(path, self.evidence["sources"][key])
            if key == "gerber" and not self._package:
                ensure_current_board(source,data)
        from ._sop.generic_import import _plain
        for item in self._cache:
            _plain(item[0])
            checked(*item)
        _board(source, payload, self.evidence["geometry"])
        # A review may contain only pending R/Cs. Never borrow models from an earlier preview.
        loaded = dict(payload, models=[], smt_models=[], smt_assets={})
        if self._package:
            with TemporaryDirectory(prefix="wavecam-readback-") as folder:
                path = Path(folder)/"review.wcsop"
                path.write_bytes(self._package)
                loaded = bind_reference(payload,source,path)
        if confirmed_rc:
            loaded = self._rc.include(loaded,self.evidence,confirmed_rc)
        if confirmed_named:
            loaded = self._named.include(loaded,self.evidence,confirmed_named)
        return loaded


def analyze_sources(source, payload, gerber, bom, cpl, cache, *, unit="mm", confirmed=False):
    need(confirmed is True, "需确认同版单板、坐标基准和方向")
    need(unit == "mm", "当前 SOP 坐标核验只支持毫米 CPL")
    from ._sop.generic_import import FRAME, import_manufacturing
    from ._sop.sop_model_library_service import select_profile
    from ._sop.sop_model_registry import digest
    from ._sop.sop_universal_model_bridge import analyze_product_candidates
    from ._sop.sop_universal_model_match import checked, LICENSE_PIN
    from ._sop.sop_wavecam_exchange import write_exchange, SCENE_SCHEMA

    paths = {k:Path(p).expanduser().absolute() for k,p in dict(gerber=gerber,bom=bom,cpl=cpl).items()}
    product = import_manufacturing(**paths, unit=unit, same_revision=True, frame=FRAME,
                                   gerber_scope="single", cpl_scope="single")
    report = product.report
    solid = _board(source,payload,report["geometry"])
    pins = report["sources"]
    raw = {k:_checked(path,pins[k]) for k,path in paths.items()}
    ensure_current_board(source,raw["gerber"])
    need(not report["source_audit"]["bom_issues"], "BOM 检查失败，请检查位号、数量和装配状态")
    profile, _ = select_profile(_profiles(cache))
    need(profile is not None, "未找到经 SOP 索引和授权文件核验的本机 KiCad 10.0.4 缓存")
    sop = analyze_product_candidates(product,digest(report),profiles=[profile])
    result = sop["analysis"]
    need(result and result["source_bytes_verified"] and result["sources"] == pins, "三源复读核验失败")
    frame = result["numeric_frame"]
    need(frame["numeric_consensus_passed"] and frame["scope_confirmed"] and not frame["blockers"]
         and frame["accepted_transform"] == dict(rotation_deg=0., mirror_y=False, translation_mm=[0.,0.]),
         "三源坐标无法核对，需同原点、同方向、无镜像的单板文件")
    contact = Contacts(product.board,solid)
    records = []
    def read(root, rel, pin, limit=64 << 20):
        item = (root, rel, pin, limit)
        data = checked(*item)
        records.append(item)
        return data
    read(profile.index_path.parent,profile.index_path.name,profile.index_sha256)
    read(profile.footprint_root,"LICENSE.md",LICENSE_PIN,65536)
    license_text = read(profile.model_root,"LICENSE.md",LICENSE_PIN,65536).decode("utf-8")
    accepted, rejected, models, assets, meshes, layouts = {}, {}, [], {}, {}, {}
    through, dipped = None, []
    triangles = 0
    for ref,row in result["rows"].items():
        try:
            best = candidates(row,report["rows"][ref])
            fp = best["footprint"]
            pin = best["source_sha256"]
            if best["mount"] == "DIP":
                from .direct_dip import ThroughHoles
                need(contact.safe == {"top","bottom"}, "插件需完整双面正片铜层")
                if through is None:
                    through = ThroughHoles(product, sop, raw["gerber"], solid)
                lib, short = fp.split(":")
                footprint = read(profile.footprint_root,f"{lib}.pretty/{short}.kicad_mod",
                                 best["footprint_sha256"],131072)
                step = read(profile.model_root,best["path"],pin)
                cp = report["rows"][ref]["cpl_records"][0]
                model, proof = through.bind(ref,row,cp,best,footprint,step)
                triangles += len(model["triangles"])
                dipped.append(model)
                accepted[ref] = dict(**proof, footprint=fp, tier=best["tier"], source_sha256=pin)
                continue
            if fp not in layouts:
                lib, short = fp.split(":")
                footprint = read(profile.footprint_root,f"{lib}.pretty/{short}.kicad_mod",
                                 best["footprint_sha256"],131072)
                layouts[fp] = pad_shapes(footprint,best)
            if pin not in meshes:
                step = read(profile.model_root,best["path"],pin)
                meshes[pin] = mesh_step(step,Path(best["path"]).stem,pin)
            asset, soles, dims = meshes[pin]
            proof = contact.verify(ref,row,best,layouts[fp],soles)
        except (ValueError,OSError,KeyError,TypeError,IndexError,RuntimeError) as exc:
            rejected[ref] = str(exc) or type(exc).__name__
            continue
        triangles += len(asset["faces"])
        name = asset["name"]
        need(triangles <= MAX_TRIANGLES and len(models) < 1000, "静态参考超过渲染上限")
        need(name not in assets or assets[name]["source_sha256"]==pin, "模型同名且内容不同")
        assets[name] = asset
        models.append(dict(ref=ref, asset=name, source_sha256=pin, production_approved=False,
                           **{k:proof[k] for k in ("side","xy","angle")}))
        accepted[ref] = dict(**proof, footprint=fp, tier=best["tier"], source_sha256=pin,
                             step_envelope_mm=dims, colors=sorted({x[0] for x in asset["faces"]}))
    evidence = dict(sources=pins, geometry=report["geometry"], counts=report["counts"],
                    diagnostic=sop, accepted=accepted, rejected=rejected, triangles=triangles,
                    static_reference_only=True, production_approved=False, physical_fit_verified=False)
    package = b""
    if models or dipped:
        need(triangles <= MAX_TRIANGLES and len(models)+len(dipped) <= 1000, "静态参考超过渲染上限")
        scene = dict(schema=SCENE_SCHEMA, production_approved=False, models=dipped, smt_models=models,
                     smt_assets=assets, model_license_text=license_text,
                     reference_license="KiCad 10.0.4, CC BY-SA 4.0 with library exception",
                     board=dict(bounds=list(solid["bounds"]), thickness=solid["thickness"]),
                     draft=dict(sources=pins, production_approved=False))
        with TemporaryDirectory(prefix="wavecam-direct-") as folder:
            path = Path(folder)/"review.wcsop"
            info = write_exchange(path,scene,raw,pins)
            evidence["exchange_sha256"] = info["sha256"]
            package = path.read_bytes()
    pending = prepare_rc(result["rows"],report,raw,profile,contact,evidence)
    named = prepare_named(result["rows"],report,raw,frame,profile,contact,evidence)
    return Review(evidence, paths, tuple(records), package, pending, named)
