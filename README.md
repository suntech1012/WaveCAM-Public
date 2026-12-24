# WaveCAM

Local-first Windows PCB/PCBA CAM and DFM workbench. View Gerber and Excellon manufacturing data; preview PCB appearance, design panel arrangements, compare revision geometry, and review manufacturability.

## Version 1.5.0

- Ordered copper surface geometry, same-layer copper spacing, solder-mask web, layer-level annular ring, and copper-to-board-edge measurement.
- SMT and DIP/wave-solder pad clearance screening; optional BOM and placement data for body-clearance analysis.
- ICT, depaneling, coating and planar rework access checks with explicit process geometry.
- Unified DFM review window with a single Start Review action, optional AI, category filters, measured values, limits, evidence, and CSV export.

Results are engineering screening, not IPC acceptance, full electrical DRC, or production certification. Missing evidence is explicitly marked. The default rules contain no vendor or employer-specific manufacturing checklist or threshold set.

## Windows download

[Download WaveCAM 1.5.0 Windows x64](https://github.com/suntech1012/WaveCAM-Public/releases/tag/v1.5.0). Extract the portable ZIP and run WaveCAM.exe on Windows 10/11 (64-bit); keep its _internal folder intact. This is an unsigned build. The matching open-source library source archive and SHA-256 checksums are available on the same release page. [Binary licenses and build information](BINARY-LICENSES.md).

## Run from source

Requires Python 3.10+ on Windows.

~~~powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m clearcam samples\dfm_acceptance
~~~

Open DFM review from the Analysis menu, import any process checklist you are authorized to use, optionally add BOM or process geometry, then click Start Review. The included board and tests use synthetic fixtures. See [PCBA-POST.md](PCBA-POST.md) for optional JSON input geometry.

Optional AI requires a configured model endpoint; review the confirmation dialog and send only materials you are authorized to disclose.

## Build

~~~powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\packaging\build_windows.ps1 -Python .\.venv\Scripts\python.exe
~~~

The build script creates and tests a local Windows executable. Third-party Python, Qt/PySide6, Shapely and other dependencies have their own licenses. Public executable distribution requires the applicable dependency notices and source-access arrangements. This repository does not include internal rule files, real PCB/BOM data, or private project history.

## License

The original public-edition source is licensed under [Apache-2.0](LICENSE). Third-party components retain their respective licenses; see [THIRD-PARTY.md](THIRD-PARTY.md). Private rule packages, employer data, and private repository history are explicitly excluded from this publication.


