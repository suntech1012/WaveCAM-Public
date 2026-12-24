"""Local configuration only. No transport or access to board data."""
import ctypes as ct
from ctypes import wintypes as wt
from hashlib import sha256
from ipaddress import ip_address
import re
import sys
from typing import NamedTuple
from urllib.parse import urlsplit


class Provider(NamedTuple):
    name: str
    base: str
    style: str = "openai"


STYLES = {"openai": "OpenAI Chat 兼容", "anthropic": "Anthropic Messages"}
PROVIDERS = {
    "openai": Provider("OpenAI", "https://api.openai.com/v1"),
    "anthropic": Provider("Anthropic", "https://api.anthropic.com/v1", "anthropic"),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "xai": Provider("xAI", "https://api.x.ai/v1"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com/v1"),
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1"),
    "qwen": Provider("阿里云通义千问 · 北京", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    "openrouter": Provider("OpenRouter · 网关", "https://openrouter.ai/api/v1"),
    "custom": Provider("自定义", ""),
}


def canonical_base(raw):
    # Restrict to unambiguous ASCII hosts and literal path segments.
    if not raw.isascii() or re.search(r"[\x00-\x20\x7f@?#%\\]", raw):
        raise ValueError
    url = urlsplit(raw)
    host = url.hostname
    if not host or url.scheme not in ("https", "http") or url.port == 0:
        raise ValueError
    try:
        addr = ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        ) or re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", host.split(".")[-1]):
            raise ValueError
        local = host == "localhost"
    else:
        local = addr.is_loopback
        host = f"[{addr}]" if addr.version == 6 else str(addr)
    if url.scheme == "http" and not local:
        raise ValueError
    port = f":{url.port}" if url.port else ""
    if url.netloc.lower() != host + port:
        raise ValueError
    if url.port == (443 if url.scheme == "https" else 80):
        port = ""
    if not re.fullmatch(r"(?:/[a-zA-Z0-9._~-]+)*/?", url.path) or any(
        part in (".", "..") for part in url.path.split("/")
    ):
        raise ValueError
    return f"{url.scheme}://{host}{port}{url.path.rstrip('/')}"


def credential_target(provider, base, style):
    preset = PROVIDERS[provider]
    base = canonical_base(base)
    if style not in STYLES or (preset.base and (base, style) != (preset.base, preset.style)):
        raise ValueError
    return f"WaveCAM/LLM/{provider}/{style}/" + sha256(base.encode()).hexdigest()


class _Credential(ct.Structure):
    _fields_ = [
        ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ct.c_void_p),
        ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD),
        ("Attributes", ct.c_void_p), ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR),
    ]


class CredentialStore:
    """Current Windows user, generic credentials, local machine persistence."""
    def __init__(self):
        self.api = None
        if sys.platform != "win32":
            return
        try:
            api = ct.WinDLL("advapi32.dll", use_last_error=True)
            api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ct.c_void_p)]
            api.CredWriteW.argtypes = [ct.POINTER(_Credential), wt.DWORD]
            api.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
            api.CredFree.argtypes = [ct.c_void_p]
            api.CredFree.restype = None
            self.api = api
        except (OSError, AttributeError):
            pass

    @staticmethod
    def _missing():
        if ct.get_last_error() != 1168:  # ERROR_NOT_FOUND
            raise OSError
        return False

    def exists(self, target):
        ptr = ct.c_void_p()
        if not self.api.CredReadW(target, 1, 0, ct.byref(ptr)):
            return self._missing()
        self.api.CredFree(ptr)
        return True

    def read(self, target):
        if self.api is None:
            raise OSError
        ptr = ct.c_void_p()
        if not self.api.CredReadW(target, 1, 0, ct.byref(ptr)):
            self._missing()
            return None
        try:
            item = ct.cast(ptr, ct.POINTER(_Credential)).contents
            if not item.CredentialBlob or not 0 < item.CredentialBlobSize <= 2560:
                raise ValueError
            return ct.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-8")
        finally:
            self.api.CredFree(ptr)

    def update(self, target, key):
        if self.api is None:
            raise OSError
        if key is None:
            if not self.api.CredDeleteW(target, 1, 0):
                self._missing()
            return
        data = ct.create_string_buffer(key.encode("utf-8"))
        try:
            size = ct.sizeof(data) - 1
            if not 0 < size <= 2560:
                raise ValueError
            item = _Credential(Type=1, TargetName=target, Persist=2, UserName="WaveCAM",
                               CredentialBlobSize=size, CredentialBlob=ct.addressof(data))
            if not self.api.CredWriteW(ct.byref(item), 0):
                raise OSError
        finally:
            ct.memset(data, 0, ct.sizeof(data))
