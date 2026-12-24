import json
import struct
import zlib

import pytest
from PySide6.QtGui import QColor, QImage

from clearcam import dfm_assembly as assembly
from clearcam.dfm_assembly import AssemblyEvidence, parse_observations, read_photo, select_refs
from clearcam.dfm_bom import read_bom


def test_bom_local_index_requires_explicit_unambiguous_state(tmp_path):
    p = tmp_path / "parts.csv"
    p.write_text(
        "RefDes,Qty,Fitted,DNP,Value\n"
        "D1,1,yes,no,PRIVATE_VALUE\n"
        "R01-R03,3,,Yes,100\n"
        "U1,1,,,chip\n"
        "D2,1,no,no,part\n"
        "D3,1,maybe,yes,part\n"
        "D4,1,yes,,part\n"
        "D4,1,no,,part\n"
        '"C1,C1",1,yes,,part\n'
        "C2,0,0,,part\n",
        encoding="utf-8",
    )
    result = read_bom(p)
    assert result.index == {
        "D1": ("normal", (2,)), "R01": ("dnp", (3,)), "R02": ("dnp", (3,)),
        "R03": ("dnp", (3,)), "U1": ("unknown", (4,)), "D2": ("unknown", (5,)),
        "D3": ("unknown", (6,)), "D4": ("unknown", (7, 8)), "C1": ("unknown", (9,)),
        "C2": ("dnp", (10,)),
    }
    assert "PRIVATE_VALUE" not in repr(result.index)
    assert select_refs("d1，R02；d1  u1", result.index) == (
        ("D1", "normal", (2,)), ("R02", "dnp", (3,)), ("U1", "unknown", (4,)),
    )


def test_quantity_only_is_not_placement(tmp_path):
    path = tmp_path / "parts.tsv"
    path.write_text("位号\t数量\nU1\t1\nR1\t0\n", encoding="utf-8")
    result = read_bom(path)
    assert result.fitted == 2  # preserve the offline quantity check
    assert result.index == {"U1": ("unknown", (2,)), "R1": ("unknown", (3,))}
    assert any("数量 0" in issue[2] for issue in result.issues)


def test_excel_flags_and_ranges(tmp_path):
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.append(["位号", "是否贴装", "不装", "方向"])
    sheet.append(["D01-D02", True, None, "右"])
    sheet.append(["U9", None, 1, "上"])
    sheet.append(["C2", None, 0, "下"])
    sheet.append(["J5", False, False, "左"])
    file = tmp_path / "parts.xlsx"
    book.save(file)
    assert read_bom(file).index == {
        "D01": ("normal", (2,)), "D02": ("normal", (2,)), "U9": ("dnp", (3,)),
        "C2": ("normal", (4,)), "J5": ("unknown", (5,)),
    }


@pytest.mark.parametrize("bad", ["", "x", "R1-R3", "R1 unknown", "R1,<D2>", "R15",
                                 ",".join(f"R{i}" for i in range(13))])
def test_ref_selection_validation(bad):
    index = {f"R{i}": ("normal", (i + 2,)) for i in range(13)}
    assert len(select_refs(",".join(list(index)[:12]), index)) == 12
    with pytest.raises(ValueError):
        select_refs(bad, index)


def _png_chunks(data):
    pos = 8
    while pos < len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        yield data[pos + 4:pos + 8]
        pos += length + 12
    assert pos == len(data)


def test_png_strips_metadata_flattens_hidden_pixels_and_downscales(tmp_path):
    image = QImage(2400, 120, QImage.Format.Format_ARGB32)
    image.fill(QColor(32, 150, 185, 0))
    image.setPixelColor(0, 0, QColor("black"))
    image.setText("Title", "PRIVATE_SERIAL")
    image.setDotsPerMeterX(40123)
    path = tmp_path / "PRIVATE_SOURCE.png"
    assert image.save(str(path))
    assert b"PRIVATE_SERIAL" in path.read_bytes()
    photo = read_photo(path)
    assert (photo.width, photo.height) == (2000, 100)
    assert set(_png_chunks(photo.data)) == {b"IHDR", b"IDAT", b"IEND"}
    assert b"PRIVATE" not in photo.data
    pixels = QImage.fromData(photo.data)
    assert not pixels.hasAlphaChannel()
    assert pixels.pixelColor(10, 10) == QColor("white")
    assert pixels.pixelColor(0, 0) != QColor("white")


def test_jpeg_orientation_baked_in_without_exif_or_comment(tmp_path):
    image = QImage(160, 80, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    path = tmp_path / "source.JPEG"
    assert image.save(str(path))
    original = path.read_bytes()
    # Synthetic EXIF orientation 6 (90 degrees clockwise), plus an unrelated comment.
    tiff = b"II" + struct.pack("<HIHHHIHI", 42, 8, 1, 0x112, 3, 1, 6, 0) + b"\x00\x00"
    exif = b"Exif\x00\x00" + tiff
    comment = b"PRIVATE_COMMENT"
    path.write_bytes(original[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
                     + b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment + original[2:])
    photo = read_photo(path)
    assert (photo.width, photo.height) == (80, 160)
    assert set(_png_chunks(photo.data)) == {b"IHDR", b"IDAT", b"IEND"}
    assert b"PRIVATE" not in photo.data and b"Exif" not in photo.data


@pytest.mark.parametrize("data", [b"", b"GIF89a", b"<svg/>", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"])
def test_reject_empty_invalid_and_disguised_images(tmp_path, data):
    path = tmp_path / "input.png"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        read_photo(path)


@pytest.mark.parametrize("w,h", [(29, 80), (6001, 40), (5000, 5000)])
def test_header_size_limit_before_decode(tmp_path, w, h):
    path = tmp_path / "synthetic.png"
    image = QImage(40, 40, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(path))
    raw = bytearray(path.read_bytes())
    raw[16:24] = struct.pack(">II", w, h)
    raw[29:33] = struct.pack(">I", zlib.crc32(raw[12:29]))
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="像素"):
        read_photo(path)


def test_input_and_normalized_size_limits(tmp_path, monkeypatch):
    path = tmp_path / "limit.png"
    with path.open("wb") as fp:
        fp.truncate(assembly.MAX_FILE + 1)
    with pytest.raises(ValueError, match="12 MiB"):
        read_photo(path)
    image = QImage(50, 50, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(path))
    assert assembly.MAX_WIRE_IMAGE == 4 * 1024 * 1024
    monkeypatch.setattr(assembly, "MAX_WIRE_IMAGE", len(read_photo(path).data) - 1)
    with pytest.raises(ValueError, match="4 MiB"):
        read_photo(path)


@pytest.fixture
def photo(tmp_path):
    image = QImage(100, 60, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    path = tmp_path / "drawing.png"
    assert image.save(str(path))
    return read_photo(path)


SELECTED = (("D1", "normal", (1201,)), ("D2", "dnp", (1302,)), ("R1", "unknown", (3,)))
BOX = [20, 30, 400, 200]


def record(ref="D1", state="fitted", marker="right", bbox=BOX):
    return dict(ref=ref, state=state, marker=marker, bbox=bbox)


def answer(*rows):
    return json.dumps({"observations": rows})


def test_selection_constraints_and_local_only_marker(photo):
    with pytest.raises(ValueError):
        AssemblyEvidence(photo, "custom", SELECTED)
    with pytest.raises(ValueError):
        AssemblyEvidence(photo, "top", SELECTED, "left")
    with pytest.raises(ValueError):
        AssemblyEvidence(photo, "top", SELECTED[:1], "45")
    with pytest.raises(ValueError):
        AssemblyEvidence(photo, "top", SELECTED[:1] * 2)
    evidence = AssemblyEvidence(photo, "bottom", SELECTED[:1], "left")
    other = AssemblyEvidence(photo, "bottom", (("D1", "dnp", (88,)),), "top")
    assert evidence.blocks("openai") == other.blocks("openai")
    assert evidence.blocks("anthropic") == other.blocks("anthropic")
    assert json.loads(evidence.summary()) == {"side": "bottom", "references": ["D1"]}
    with pytest.raises(ValueError):
        evidence.blocks("unsupported")


def test_local_comparison_is_ordered_no_automatic_pass_or_inference(photo):
    evidence = AssemblyEvidence(photo, "top", SELECTED)
    results = parse_observations(answer(record("D2"), record("D1", "dnp")), evidence)
    assert [f.ref for f in results] == ["D1", "D2", "R1"]
    assert [f.status for f in results] == ["疑似不一致", "疑似不一致", "待补证据"]
    assert "1201" in results[0].detail and "1302" in results[1].detail
    assert results[2].box is None and "不能据此判断缺件" in results[2].detail
    results = parse_observations(answer(record(), record("D2", "dnp"), record("R1", "dnp")), evidence)
    assert [f.status for f in results] == ["已提取证据，待人工确认"] * 2 + ["待补证据"]
    assert all("通过" not in f.detail and "通过" not in f.status for f in results)
    unknown = record("D1", "unknown", "unknown", None)
    assert parse_observations(answer(unknown), evidence) == parse_observations(answer(), evidence)
    assert all(f.status == "待补证据" for f in parse_observations(answer(), evidence))


def test_compare_marker_only_if_verified_in_image_coordinates(photo):
    evidence = AssemblyEvidence(photo, "bottom", SELECTED[:1], "left")
    result, = parse_observations(answer(record()), evidence)
    assert result.status == "疑似不一致" and "方向标记" in result.detail and result.box == tuple(BOX)
    result, = parse_observations(answer(record(state="unknown", marker="left")), evidence)
    assert result.status == "待补证据"
    result, = parse_observations(answer(record(marker="unknown")), evidence)
    assert result.status == "待补证据"
    result, = parse_observations(answer(record(marker="left", bbox=[0, 0, 1000, 480])), evidence)
    assert result.status == "已提取证据，待人工确认"


@pytest.mark.parametrize("bad", [
    None, "", "[]", "{}", '{"observations":null}', '{"observations":[],"verdict":"ok"}',
    '{"observations":[],"observations":[]}', answer(record()).replace('"D1"', '"D2","ref":"D1"'),
    answer(record(), record()), answer(record("X9")), answer(record("d1")), answer(record(["D1"])),
    answer(record(state="normal")), answer(record(marker="north")), answer(record(state=None)),
    answer(record() | {"reason": "anything"}), answer({"ref": "D1"}), answer(123),
    answer(record(), record("D2"), record("R1"), record()), answer() + " extra",
    answer() + " " * 14_000, "[" * 2000 + "]" * 2000,
])
def test_reject_malformed_or_out_of_scope_observations(photo, bad):
    with pytest.raises(ValueError):
        parse_observations(bad, AssemblyEvidence(photo, "top", SELECTED))


@pytest.mark.parametrize("bbox", [
    None, False, {}, "0,1,2,3", [1, 2, 3], [1, 2, 3, 4, 5], [False, 0, 50, 50],
    [0, 0, 40.0, 50], [0, 0, "1", 2], [-1, 0, 3, 4], [0, 0, 1001, 200],
    [0, 50, 20, 40], [40, 5, 40, 15], [2, 2, 3, 2], [0, 0, 1000, 481],
])
def test_invalid_bbox_rejects_entire_answer(photo, bbox):
    evidence = AssemblyEvidence(photo, "top", SELECTED)
    with pytest.raises(ValueError):
        parse_observations(answer(record(), record("D2", "unknown", "left", bbox)), evidence)
    with pytest.raises(ValueError):
        parse_observations(answer(record(bbox=bbox, marker="unknown")), evidence)
