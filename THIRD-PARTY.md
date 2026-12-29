# Third-party components

WaveCAM original public-edition source is Apache-2.0. The following dependencies are not relicensed by WaveCAM.

- [CPython](https://www.python.org/downloads/source/) – PSF license and bundled components.
- [Qt for Python / PySide6 / Shiboken6](https://doc.qt.io/qtforpython-6/licenses.html) and [Qt](https://doc.qt.io/qt-6/licensing.html) – community distribution, LGPL-3.0 (or other applicable upstream terms). Qt third-party notices: https://doc.qt.io/qt-6/licenses-used-in-qt.html.
- [Shapely](https://github.com/shapely/shapely) – BSD-3-Clause; [GEOS](https://libgeos.org/) – LGPL-2.1-or-later.
- [openpyxl](https://pypi.org/project/openpyxl/) – MIT; [et-xmlfile](https://pypi.org/project/et-xmlfile/) – MIT.
- [NumPy](https://github.com/numpy/numpy) – BSD-3-Clause and bundled component licenses.
- [PyInstaller](https://github.com/pyinstaller/pyinstaller) – GPL-2.0-or-later with the special exception for distributed applications, as specified by the upstream project.
- Optional packages are governed by their own licenses.

Source checkouts do not vendor dependency binaries; install them from their official distributions. Public binary releases must include their actual version manifest, applicable notices, source-access information and separate replaceable shared libraries.

## Optional 3D runtime for the 2026-12-29 source preview

- Qt WebEngine includes Chromium: https://doc.qt.io/qt-6/qtwebengine-licensing.html and https://doc.qt.io/qt-6/licensing.html. The previous public binary notices are specific to v1.5.0; a new binary must identify its exact Qt components, license texts and corresponding sources.
- Open CASCADE Technology and CadQuery OCP: https://dev.opencascade.org/ and https://github.com/CadQuery/OCP. The pinned optional `cadquery-ocp-novtk` distribution includes its own corresponding-source and third-party notices; retain them.
- The KiCad public library reference index is separately attributed and licensed: [index provenance](src/clearcam/_sop/modeling/README.md). No full model cache is distributed.
