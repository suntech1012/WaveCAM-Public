"""Open ZIP and standard single-volume RAR Gerber projects locally."""

from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from .model import Board
from .project import is_jlc_cam_bare_name, is_supported, load_directory

ARCHIVE_SUFFIXES = {".zip", ".rar", ".tgz", ".odb", ".odb++"}
# Common archives this tool deliberately does not unpack (would need an external tool).
UNSUPPORTED_ARCHIVE_SUFFIXES = {".7z", ".tar", ".gz", ".bz2", ".xz"}

_TEMP_ROOT: Path | None = None
_MARKER = ".extracted"


class ArchiveError(ValueError):
    """Raised when an archive cannot be read or contains no Gerber data."""


def is_archive(path: str | Path) -> bool:
    return (Path(path).suffix.lower() in ARCHIVE_SUFFIXES
            or str(path).lower().endswith(".tar.gz"))


def _windows_path(path: Path) -> Path:
    """Use extended Win32 paths for absolute local/UNC paths, never raw member names.

    The long-path policy and the executable's manifest can differ between the
    developer's Python and the frozen application. Do not change either setting.
    """
    if os.name != "nt":
        return path
    raw = os.path.abspath(path)
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        return Path(raw)
    if raw.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + raw[2:])
    return Path("\\\\?\\" + raw)


def _temp_root() -> Path:
    global _TEMP_ROOT
    if _TEMP_ROOT is None:
        # Keep the prefix on cleanup too: shutil must reach the longest child.
        parent = _windows_path(Path(tempfile.gettempdir()))
        _TEMP_ROOT = Path(tempfile.mkdtemp(prefix="cam_", dir=parent)).resolve()
        atexit.register(shutil.rmtree, _TEMP_ROOT, True)
    return _TEMP_ROOT


def _member_name(info: zipfile.ZipInfo) -> str:
    """Decode a member name; Windows archivers store GBK without the UTF-8 flag."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


def _inside(root: Path, name: str) -> Path | None:
    """Resolve a member path, refusing absolute paths and ``..`` escapes."""
    parts = Path(name).parts
    if not parts or any(part in {"..", "/", "\\"} for part in parts):
        return None
    target = (root / name).resolve()
    if root.resolve() not in target.parents:
        return None
    return target


def _extract_zip(archive: Path, dest: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                name = _member_name(info)
                # The archive namespace is untrusted even under extended-length
                # Win32 paths. Keep regular, supported CAM members only.
                mode = stat.S_IFMT(info.external_attr >> 16)
                if (info.is_dir() or mode not in (0, stat.S_IFREG) or
                        (info.create_system == 0 and info.external_attr & 0x400)):
                    continue
                target = _archive_target(dest, name)
                if target is None:
                    continue
                if target.suffix.lower() in {".gm", ".extrep"} and info.file_size > (4 << 20):
                    continue
                if is_jlc_cam_bare_name(target) and info.file_size > (32 << 20):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with bundle.open(info) as source, target.open("xb") as sink:
                        shutil.copyfileobj(source, sink)
                except FileExistsError as error:
                    raise ArchiveError("ZIP 内有重名 Gerber 文件，无法安全区分") from error
    except zipfile.BadZipFile as error:
        raise ArchiveError(f"压缩包已损坏：{error}") from error


_RAR_PREFIXES = (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")
_RAR_TIMEOUT = 45
_RAR_MAX_ENTRIES = 8192
_RAR_MAX_MEMBER = 128 * 1024 * 1024
_RAR_MAX_STREAM = 512 * 1024 * 1024
_WIN_DEVICES = {"con", "prn", "aux", "nul", "conin$", "conout$"} | {
    f"{kind}{number}" for kind in ("com", "lpt") for number in "123456789¹²³"
}


class _BoundedStream:
    """Bound total uncompressed bytes, including skipped entries and metadata."""

    def __init__(self, source):
        self.source = source
        self.left = _RAR_MAX_STREAM

    def read(self, size):
        if size < 0:
            raise ArchiveError("RAR 解压请求过大")
        chunk = self.source.read(min(size, self.left + 1))
        self.left -= len(chunk)
        if self.left < 0:
            raise ArchiveError("RAR 解压后超过 512 MB，已停止读取")
        return chunk


def _archive_target(dest: Path, member: str) -> Path | None:
    # Reject unsafe names before joining with a trusted, possibly extended root.
    relative = PurePosixPath(member.replace("\\", "/"))
    if relative.is_absolute() or not relative.parts or len(relative.parts) > 32:
        return None
    for part in relative.parts:
        if (part == ".." or part.endswith((".", " ")) or
                any(ord(ch) < 32 or ch in '<>:"|?*' for ch in part) or
                part.split(".", 1)[0].rstrip().casefold() in _WIN_DEVICES):
            return None
    entry = Path(relative.name)
    if (not is_supported(entry) and not is_jlc_cam_bare_name(entry)
            and entry.suffix.lower() not in {".gm", ".extrep"}):
        return None
    return _inside(dest, str(relative))


def _unpack_rar_stream(source, dest: Path) -> None:
    seen = set()
    bounded = _BoundedStream(source)
    with tarfile.open(fileobj=bounded, mode="r|") as bundle:
        for index, member in enumerate(bundle, 1):
            if index > _RAR_MAX_ENTRIES:
                raise ArchiveError("RAR 内文件过多，已停止读取")
            if not member.isfile():
                continue
            if member.size < 0 or member.size > _RAR_MAX_MEMBER:
                raise ArchiveError("RAR 内单个文件超过 128 MB，已停止读取")
            target = _archive_target(dest, member.name)
            if target is None:
                continue
            key = str(target.relative_to(dest.resolve())).casefold()
            if key in seen:
                raise ArchiveError("RAR 内有重名 Gerber 文件，无法安全区分")
            seen.add(key)
            stream = bundle.extractfile(member)
            if stream is None:
                raise ArchiveError("RAR 内的 Gerber 文件无法读取")
            target.parent.mkdir(parents=True, exist_ok=True)
            with stream, target.open("xb") as sink:
                shutil.copyfileobj(stream, sink, length=256 * 1024)
    # Read remaining TAR padding without dropping the pipe while bsdtar writes.
    while bounded.read(64 * 1024):
        pass


def _rar_decoder() -> Path:
    if os.name != "nt":
        raise ArchiveError("当前 RAR 支持依赖 Windows 自带的 tar.exe；可先转成 ZIP")
    tar = Path(os.environ.get("SystemRoot", r"C:\\Windows")) / "System32" / "tar.exe"
    if not tar.is_file():
        raise ArchiveError("未找到 Windows 自带的 tar.exe；请先解压 RAR 或转成 ZIP")
    return tar


@contextmanager
def _system_decoder_env():
    """Do not load our packaged Qt DLL dependencies in a Windows system tool."""
    bundled = getattr(sys, "_MEIPASS", None)
    if os.name != "nt" or not bundled:
        yield None
        return
    import ctypes
    kernel = ctypes.windll.kernel32
    env = dict(os.environ)
    base = Path(bundled).parent.resolve()
    path_entries = []
    for entry in env.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        try:
            if Path(entry).resolve().is_relative_to(base):
                continue
        except (OSError, ValueError):
            pass
        path_entries.append(entry)
    env["PATH"] = os.pathsep.join(path_entries)
    kernel.SetDllDirectoryW(None)
    try:
        yield env
    finally:
        kernel.SetDllDirectoryW(str(bundled))


def _extract_rar(archive: Path, dest: Path) -> None:
    timed_out = threading.Event()
    error_text = "无法读取 RAR：文件可能已损坏、加密、分卷，或压缩方式不受支持。请先解压或转成 ZIP。"
    try:
        with archive.open("rb") as f:
            signature = f.read(8)
        if not signature.startswith(_RAR_PREFIXES):
            raise ArchiveError("文件不是有效的 RAR 压缩包")
        decoder = _rar_decoder()
        # bsdtar reads the RAR and writes a TAR stream to stdout; it does not
        # write any member paths itself. shell=False and a trusted executable.
        with _system_decoder_env() as env:
            child = subprocess.Popen(
                [str(decoder), "-c", "-f", "-", "--format", "pax", "@" + str(archive.resolve())],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=str(decoder.parent), env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        with child as process:
            def stop():
                timed_out.set()
                if process.poll() is None:
                    process.kill()

            watchdog = threading.Timer(_RAR_TIMEOUT, stop)
            watchdog.daemon = True
            watchdog.start()
            try:
                _unpack_rar_stream(process.stdout, dest)
                process.stdout.close()
                code = process.wait(timeout=5)
                if timed_out.is_set():
                    raise ArchiveError("RAR 解压超时，请先解压或拆成较小的 ZIP")
                if code:
                    raise ArchiveError(error_text)
            finally:
                watchdog.cancel()
                if process.poll() is None:
                    process.kill()
    except (tarfile.TarError, OSError, subprocess.TimeoutExpired) as error:
        if timed_out.is_set():
            raise ArchiveError("RAR 解压超时，请先解压或拆成较小的 ZIP") from error
        raise ArchiveError(error_text) from error


def _project_dir(root: Path) -> Path:
    """Deepest-most directory holding the most supported files (nested folders)."""
    best: tuple[tuple[int, int], Path] | None = None
    for directory, _subdirs, files in os.walk(root):
        count = sum(1 for name in files if is_supported(Path(directory) / name))
        if not count:
            continue
        depth = len(Path(directory).relative_to(root).parts)
        key = (count, -depth)
        if best is None or key > best[0]:
            best = (key, Path(directory))
    if best is None:
        raise ArchiveError("压缩包里没有 Gerber / Excellon 文件")
    return best[1]


def _dest_dir(archive: Path) -> Path:
    """Reusable extraction folder per archive (name + size + mtime)."""
    archive = _windows_path(archive)  # identical cache keys with/without Win32 prefix
    meta = archive.stat()
    # A cache key is not a display name. Avoid repeating a long project title
    # in the extraction path and keep same-name archives in separate folders.
    identity = (os.fsencode(archive.resolve()) +
                f"\0{meta.st_size:x}\0{meta.st_mtime_ns:x}\0profile-report-v2-bare-cam".encode("ascii"))
    base = _windows_path(_temp_root()) / hashlib.sha256(identity).hexdigest()[:24]
    candidate = base
    suffix = 1
    while True:
        if (candidate / _MARKER).exists():
            return candidate
        if not candidate.exists():
            return candidate
        suffix += 1
        candidate = Path(f"{base}-{suffix}")
        if suffix > 50:
            raise ArchiveError("无法创建解压目录，请重试")


def load_archive(path: str | Path) -> Board:
    """Extract an archive into the temp root and load it as a project."""
    archive = _windows_path(Path(path))
    if not archive.is_file():
        raise ArchiveError(f"文件不存在：{archive}")
    if not is_archive(archive):
        raise ArchiveError(f"不支持的压缩格式：{archive.suffix}")

    if archive.suffix.lower() != ".rar":
        from .odb_io import archive_board
        try:
            board = archive_board(archive)
        except ValueError as exc:
            raise ArchiveError(str(exc)) from exc
        if board is not None:
            return board

    dest = _dest_dir(archive)
    if not (dest / _MARKER).exists():
        dest.mkdir(parents=True, exist_ok=True)
        extractor = _extract_rar if archive.suffix.lower() == ".rar" else _extract_zip
        extractor(archive, dest)
        (dest / _MARKER).write_text("ok", encoding="utf-8")

    board = load_directory(_project_dir(dest))
    if not board.layers:
        raise ArchiveError("压缩包里没有可显示的 Gerber / Excellon 图层")
    board.name = archive.stem
    return board