"""Bounded, read-only virtual job tree for ODB++Design."""
import gzip
import os
import re
import stat
import tarfile
import zipfile

from .odb import parse_job

MAX_BYTES = 192 << 20
MAX_FILE = 48 << 20
MAX_COUNT = 20000
ROOT = re.compile(r"(?:^|/)matrix/matrix(?:\.z)?$")


class Job:
    def __init__(self):
        self.files = {}
        self.seen = set()
        self.total = 0
        self.count = 0

    def add(self, name, directory, size, opener):
        name = name.removeprefix("./").removesuffix("/").casefold()
        self.count += 1
        if self.count > MAX_COUNT:
            raise ValueError("成员数量超限")
        if directory and name == ".":
            return
        parts = name.split("/")
        if (len(name) > 1024 or len(parts) > 32
                or any(not p or p.endswith((" ", ".")) for p in parts)
                or any(c in name for c in "\\:\0") or name in self.seen
                or size < 0 or size > MAX_FILE or (directory and size)):
            raise ValueError(f"非法、重复或超限成员 {name[:120]}")
        self.seen.add(name)
        self.total += size
        if self.total > MAX_BYTES:
            raise ValueError("ODB++ 数据量超限")
        if not directory:
            assembly_file = (len(parts)>=4 and parts[-3]=="layers"
                             and parts[-2] in {"comp_+_top","comp_+_bot"}
                             and parts[-1]=="components")
            eda_file = len(parts)>=3 and parts[-2:]==["eda","data"]
            bom_file = len(parts)>=4 and parts[-3]=="boms" and parts[-1]=="bom"
            if parts[-1] in {"matrix", "features", "profile", "stephdr", "info"} or assembly_file or eda_file or bom_file:
                with opener() as stream:
                    data = stream.read(size + 1)
                if len(data) != size:
                    raise ValueError("成员长度异常")
                self.files[name] = data
            else:
                self.files[name] = None

    def board(self):
        for name in self.seen:
            parent = name.rpartition("/")[0]
            while parent:
                if parent in self.files:
                    raise ValueError("文件与目录冲突")
                parent = parent.rpartition("/")[0]
        roots = [k[:m.start()].lstrip("/") for k in self.files if (m := ROOT.search(k))]
        if len(roots) != 1:
            raise ValueError("需要唯一的 ODB++Design matrix/matrix")
        prefix = roots[0] + "/" if roots[0] else ""
        files = {k[len(prefix):]: v for k, v in self.files.items() if k.startswith(prefix)}
        if any(k.endswith(".z") for k in files):
            raise ValueError("不支持 ODB++ 内部 .Z 压缩，请提供未压缩工程")
        return parse_job(files)


def directory_board(path):
    # Only enter the selected job's own subtrees. Never build disk paths from matrix data.
    def regular(entry):
        st = entry.stat(follow_symlinks=False)
        if (getattr(st, "st_file_attributes", 0) & 0x400
                or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode))
                or (stat.S_ISREG(st.st_mode) and st.st_nlink != 1)):
            raise ValueError("ODB++ 不允许链接或特殊文件")
        return st

    def visit(entry):
        st = regular(entry)
        directory = stat.S_ISDIR(st.st_mode)
        job.add(entry.relative_to(path).as_posix(), directory, 0 if directory else st.st_size,
                lambda: entry.open("rb"))
        if directory:
            for child in entry.iterdir():
                visit(child)

    entries = [p for p in path.iterdir() if p.name.lower() in {"matrix", "steps", "misc"}]
    if not any(p.name.lower() == "matrix" for p in entries):
        return None
    regular(path)
    job = Job()
    for entry in entries:
        visit(entry)
    return job.board()


class LimitedStream:
    """Count decompressed tar bytes, including metadata, padding and trailing data."""
    def __init__(self, source):
        self.source = source
        self.left = MAX_BYTES

    def read(self, size):
        if size < 0 or size > MAX_FILE + 1:
            raise ValueError("tar 读取超限")
        block = self.source.read(min(size, self.left + 1))
        self.left -= len(block)
        if self.left < 0:
            raise ValueError("tar 解压超限")
        return block


def archive_board(path):
    try:
        job = Job()
        with path.open("rb") as raw:
            if os.fstat(raw.fileno()).st_size > MAX_BYTES:
                raise ValueError("压缩包超限")
            signature = raw.read(4)
            raw.seek(0)
            if path.suffix.lower() == ".zip" or signature == b"PK\x03\x04":
                # Check central directory bounds before ZipFile allocates ZipInfo objects.
                end = zipfile._EndRecData(raw)
                if not end or end[4] > MAX_COUNT or end[5] > 8 << 20:
                    raise ValueError("ZIP 目录异常或超限")
                with zipfile.ZipFile(raw) as bundle:
                    if not any(ROOT.search(i.orig_filename.lower().replace("\\", "/"))
                               for i in bundle.infolist()) and path.suffix.lower() == ".zip":
                        return None
                    for i in bundle.infolist():
                        mode = stat.S_IFMT(i.external_attr >> 16)
                        if (mode not in (0, stat.S_IFDIR if i.is_dir() else stat.S_IFREG)
                                or i.external_attr & 0x400 or i.flag_bits & 1
                                or i.compress_type not in (0, 8)):
                            raise ValueError("不支持 ZIP 链接、特殊成员、加密或压缩方式")
                        job.add(i.orig_filename, i.is_dir(), i.file_size, lambda: bundle.open(i))
            elif signature.startswith(b"\x1f\x8b"):
                with gzip.GzipFile(fileobj=raw) as gz:
                    stream = LimitedStream(gz)
                    with tarfile.open(fileobj=stream, mode="r|", bufsize=512) as bundle:
                        for member in bundle:
                            if member.type not in (b"0", b"\0", b"5") or member.sparse is not None:
                                raise ValueError("tar 链接或特殊成员")
                            job.add(member.name, member.isdir(), member.size,
                                    lambda: bundle.extractfile(member))
                    while tail := stream.read(65536):
                        if tail.strip(b"\0"):
                            raise ValueError("tar 包含额外数据")
            else:
                raise ValueError("需要 gzip tar 或 ZIP 封装的 ODB++Design，XML 和数据库不支持")
        return job.board()
    except Exception as exc:
        raise ValueError(f"无法读取工程 {path.name} ({str(exc)[:300]})") from exc

