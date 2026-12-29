"""Regression tests for Altium / CAMtastic export quirks.

These all come from a real panel export
(dyguanyf_ZTDP26032_..._V1.1) whose render looked badly incomplete until the
parser handled the four forms below.  Every case is something that silently
produced *missing* geometry rather than an error, so each one gets a guard.
"""

from pathlib import Path

import pytest

from clearcam.gerber import GerberParser, classify_layer
from clearcam.model import Point
from clearcam.project import load_directory


def parse(text: str):
    return GerberParser().parse(text, "test.gtl")


def test_bare_d03_reuses_modal_position_and_aperture():
    """Altium emits `D03*` with no coordinates: flash at the current point.

    Dropping these lost every copper flood, mask opening and pad on the panel.
    """
    layer = parse("""%FSLAX24Y24*%
%MOMM*%
%ADD10C,0.500000*%
D10*
X100000Y200000D02*
D03*
D03*
X300000Y400000D02*
D03*
M02*
""")
    assert [f.center for f in layer.flashes] == [
        Point(10, 20), Point(10, 20), Point(30, 40),
    ]
    assert [f.aperture.size_x for f in layer.flashes] == pytest.approx([0.5, 0.5, 0.5])


def test_bare_d03_after_aperture_change_uses_new_aperture():
    layer = parse("""%FSLAX24Y24*%
%MOMM*%
%ADD10C,0.500000*%
%ADD11R,1.000000X2.000000*%
D10*
X100000Y100000D02*
D11*
D03*
M02*
""")
    assert layer.flashes[0].aperture.size_x == pytest.approx(1.0)
    assert layer.flashes[0].aperture.size_y == pytest.approx(2.0)


def test_excellon_tool_definition_with_feed_speed_words():
    """Altium writes `T01F00S00C0.01181` — the diameter is not right after T01."""
    from clearcam.excellon import parse_excellon_text

    layer = parse_excellon_text("""M48
;FILE_FORMAT=2:5
INCH,TZ
;TYPE=PLATED
T01F00S00C0.01181
T08F00S00C0.03937
%
T01
X01000Y02000
T08
X03000Y04000
M30
""")
    assert layer.flashes[0].aperture.size_x == pytest.approx(0.3, abs=1e-3)
    assert layer.flashes[1].aperture.size_x == pytest.approx(1.0, abs=1e-3)


def test_inner_copper_named_with_trailing_index():
    """CAMtastic panel exports name inner layers Copper_Signal_1/2, not MidLayer."""
    assert classify_layer("8599B1663-NB2-80ZT_3P_PNL_Copper_Signal_1.gbr") == "内层线路"
    assert classify_layer("8599B1663-NB2-80ZT_3P_PNL_Copper_Signal_2.gbr") == "内层线路"
    assert classify_layer("8599B1663-NB2-80ZT_3P_PNL_Copper_Signal_Top.gbr") == "顶层线路"
    assert classify_layer("8599B1663-NB2-80ZT_3P_PNL_Copper_Signal_Bot.gbr") == "底层线路"


def test_txt_drill_is_sniffed_by_content(tmp_path: Path):
    """The ASCII drill data sits in a `.TXT` while `.DRL` is binary EIA."""
    txt = tmp_path / "board.TXT"
    txt.write_text("M48\nINCH,TZ\nT01F00S00C0.03937\n%\nT01\nX01000Y02000\nM30\n")
    binary = tmp_path / "board.DRL"
    binary.write_bytes(b"\x00\x01\x02\x03" * 512)

    board = load_directory(str(tmp_path))

    drill = [layer for layer in board.layers if layer.kind == "钻孔"]
    assert len(drill) == 1, "only the ASCII drill file should become a drill layer"
    assert len(drill[0].flashes) == 1
    assert drill[0].flashes[0].aperture.size_x == pytest.approx(1.0, abs=1e-3)
    assert any("二进制" in w for layer in board.layers for w in layer.warnings)
    assert not any(layer.name.endswith(".DRL") for layer in board.layers)