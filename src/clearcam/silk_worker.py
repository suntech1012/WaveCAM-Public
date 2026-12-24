"""Private stdin/stdout worker. No board paths, files or shared renderer state."""
import json
import os
from pathlib import Path
import pickle
import sys


def deny(*args, **kwargs):
    raise PermissionError("Offline OCR")


def offline(event, args):
    if event.startswith("socket.") and event not in ("socket.__new__", "socket.bind"):
        deny()
    if event in ("subprocess.Popen", "os.system"):
        deny()


class GeometryReader(pickle.Unpickler):
    def find_class(self, module, name):
        if module == "clearcam.model" and name in {"Point", "Draw", "Flash", "Region", "Aperture"}:
            return super().find_class(module, name)
        raise pickle.UnpicklingError("Unexpected geometry")


def run():
    sys.addaudithook(offline)
    source = Path(__file__).resolve().parents[1]
    fallback = source.parent / "build" / "wavecam-silk-ocr-20261217" / "deps"
    default = source / "ocr_deps"
    deps = Path(os.getenv("WAVECAM_OCR_DEPS") or os.getenv("WAVECAM_OCR_PREFERRED")
                or (default if default.is_dir() else fallback))
    models = Path(os.getenv("WAVECAM_OCR_MODELS") or deps / "rapidocr/models")
    if any(str(p).startswith(("//", "\\\\")) for p in (models, deps)):
        return {"error": "仅支持本地 OCR 路径。"}
    paths = {"Det.model_path": models / "PP-OCRv6_det_small.onnx",
             "Rec.model_path": models / "PP-OCRv6_rec_small.onnx",
             "Cls.model_path": models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"}
    if not all(path.is_file() for path in paths.values()):
        return {"error": "缺少本地 ONNX 模型，请检查 WAVECAM_OCR_MODELS。"}
    if not (deps / "rapidocr/__init__.py").is_file():
        return {"error": "缺少本地 RapidOCR 运行库，请检查 WAVECAM_OCR_DEPS。"}
    sys.path[:0] = [str(source), str(deps)]
    try:
        from rapidocr import RapidOCR
        from rapidocr.utils.download_file import DownloadFile
        DownloadFile.run = staticmethod(deny)
        from clearcam.model import Board, Layer, Point
        from clearcam.silk_scan import Pad, scan, candidate_pair
        engine = RapidOCR(params={**{k: str(v) for k, v in paths.items()},
                                  "Global.text_score": .4,
                                  "EngineConfig.onnxruntime.intra_op_num_threads": 2})
    except Exception as exc:
        return {"error": f"本地 RapidOCR 运行库或模型加载失败（{type(exc).__name__}），请检查 WAVECAM_OCR_DEPS。"}
    side, kind, draws, flashes, regions, order, pads, _ = GeometryReader(sys.stdin.buffer).load()
    layer = Layer("", kind, draws=draws, flashes=flashes, regions=regions,
                  native_paint_order=order)
    try:
        hits = scan(Board(layers=[layer]), side, engine)
    except ValueError as exc:
        if str(exc) == "limit":
            return {"error": "超过扫描上限（48 个分块或 2000 个结果），请使用单板。"}
        raise
    nearby_pads = [Pad(Point(x,y), w,z) for x,y,w,z in pads]
    labels = []
    for hit in hits:
        nearby = candidate_pair(hit, nearby_pads)
        candidate = [nearby[0].x, nearby[0].y] if nearby else None
        labels.append([hit.ref, (hit.bounds.left+hit.bounds.right)/2,
                       (hit.bounds.bottom+hit.bounds.top)/2, candidate])
    return {"labels": labels}


if __name__ == "__main__":
    import contextlib
    with contextlib.redirect_stdout(sys.stderr):
        try:
            result = run()
        except Exception as exc:
            result = {"error": f"本地丝印扫描失败（{type(exc).__name__}）。"}
    print(json.dumps(result, allow_nan=False), flush=True)
