"""Only immutable primitives cross into the background job."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import pickle
import subprocess
import sys
from threading import Event, Lock, Thread


@dataclass(frozen=True)
class Label:
    ref: str
    side: str
    x: float
    y: float
    candidate: tuple[float, float] | None = None
    is_candidate: bool = False

    @property
    def refdes(self):
        face = "顶面" if self.side == "top" else "底面"
        kind = "焊盘候选" if self.is_candidate else "丝印文字"
        return f"{face}{kind} {self.ref}（未核实）"


def snapshot(board, side, runtime_dir=''):
    kind = "顶层丝印" if side == "top" else "底层丝印"
    layers = [l for l in board.layers if l.kind == kind and l.object_count]
    if len(layers) != 1 or layers[0].negative:
        raise ValueError(f"需要一个非负片的有效{kind}层。")
    layer = layers[0]
    if layer.object_count > 200000 or sum(len(c) for r in layer.regions for c in r.contours) > 500000:
        raise ValueError("丝印过于复杂，请使用单板。")
    paste_kind = "顶层钢网" if side == "top" else "底层钢网"
    paste = [l for l in board.layers if l.kind == paste_kind and l.object_count]
    pads = ()
    if (len(paste) == 1 and not paste[0].negative and not paste[0].draws and not paste[0].regions
            and len(paste[0].flashes) <= 12000 and all(f.polarity == "D" for f in paste[0].flashes)):
        pads = tuple(dict.fromkeys((f.center.x, f.center.y, f.aperture.size_x, f.aperture.size_y_or_x)
            for f in paste[0].flashes if f.aperture.shape.upper() in ("R", "RECT", "O")
            and abs(f.aperture.rotation % 180) < 1e-5 and not f.aperture.hole))
    return (side, kind, layer.draws.copy(), layer.flashes.copy(), layer.regions.copy(),
            bytes(layer.native_paint_order) if layer.native_paint_order is not None else None,
            pads, runtime_dir)


class ScanJob:
    def __init__(self, geometry):
        self.geometry = geometry
        self.done = Event()
        self.lock = Lock()
        self.cancelled = False
        self.process = None
        self.error = ""
        self.labels = []
        Thread(target=self._run, daemon=True).start()

    def cancel(self):
        with self.lock:
            self.cancelled = True
            if self.process is not None and self.process.poll() is None:
                self.process.kill()

    def _run(self):
        try:
            if getattr(sys, "frozen", False):
                self.error = "此 EXE 未打包离线 OCR，请使用 WaveCAM 源码版。"
                return
            data = pickle.dumps(self.geometry, protocol=5)
            if len(data) > 32000000:
                self.error = "丝印数据过大，请使用单板。"
                return
            if self.cancelled:
                return
            script = Path(__file__).with_name("silk_worker.py")
            with subprocess.Popen(
                [sys.executable, "-I", "-B", str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1",
                         WAVECAM_OCR_PREFERRED=os.environ.get("WAVECAM_OCR_PREFERRED", "") or self.geometry[-1]),
            ) as process:
                with self.lock:
                    if self.cancelled:
                        process.kill()
                        return
                    self.process = process
                try:
                    output, _ = process.communicate(data, timeout=150)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    self.error = "本地扫描超时，请使用单板。"
                    return
                finally:
                    with self.lock:
                        self.process = None
                result = json.loads(output)
                self.error = result.get("error", "")
                self.labels = [Label(ref, self.geometry[0], x, y, tuple(c) if c else None)
                               for ref, x, y, c in result.get("labels", [])]
        except Exception as exc:
            self.error = f"本地 OCR 进程失败（{type(exc).__name__}），请检查运行环境。"
        finally:
            self.done.set()
