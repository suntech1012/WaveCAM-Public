# WaveCAM 1.5.0 · 2026-12-29 public engineering preview

Local-first Windows PCB/PCBA CAM and DFM workbench. Gerber and Excellon viewing, panel design and export, revision comparisons, nominal DFM and offline 3D reference viewing.

## What's new

- Compact panel settings, reusable presets, postage-stamp holes, curved/diagonal bridges, Mark and locating-hole editing, orientation-aware panel export.
- 3D bare-board and panel geometry with hole/slot rendering and offline reference models; optional three-source Gerber/BOM/CPL matching when independently verified evidence is available.
- Algorithm-first nominal DFM screening, including certified macro geometry. Missing evidence and unset limits are not treated as passing.

The matching private engineering build passed 1465 source tests on Windows (10 skipped) and frozen-program checks. This independent public source snapshot also passed 1465 tests on Linux (10 skipped), using a synthetic scope-test catalog instead of private rules. Visual models and nominal measurements are not production acceptance, IPC certification, board-fabricator validation or complete electrical DRC.

## Windows

The [new public source preview](https://github.com/suntech1012/WaveCAM-Public/releases/tag/v1.5.0-20261229-public-preview) is available in this repository. The previous public [v1.5.0 Windows x64 release](https://github.com/suntech1012/WaveCAM-Public/releases/tag/v1.5.0) remains available. The new 3D Windows portable binary is being separately reviewed for its bundled dependency notices and corresponding-source obligations before public redistribution. It must remain an unsigned engineering preview.

## Run from source

Python 3.10+ (the frozen Windows build used Python 3.13).

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m clearcam samples\dfm_acceptance
```

For direct original-color STEP references, install the optional `direct` dependencies and select a verified local KiCad 10.0.4 footprint/STEP cache. The isolated shared geometry/matching modules used by WaveCAM are included under `src/clearcam/_sop` with the index and its separate KiCad attribution. The standalone SOP Studio application, company templates, company manufacturing rule files, production data, keys and private repository history are not included. For 3D, use `packaging/build_windows.ps1 -Enable3D`, optionally `-DirectRuntime` with verified OCP wheel contents. The ordinary build remains available with no direct-model runtime.

Use only authorized inputs. AI is optional and requires an explicitly configured endpoint. Review data disclosure before any model request. See [PCBA-POST.md](PCBA-POST.md) for optional JSON geometry.

## Licenses

Original public WaveCAM source is [Apache-2.0](LICENSE); see [NOTICE](NOTICE), [THIRD-PARTY.md](THIRD-PARTY.md), and the [KiCad index attribution](src/clearcam/_sop/modeling/README.md). Third-party modules retain their own licenses. No employer rules or standards text have been incorporated as public thresholds.
