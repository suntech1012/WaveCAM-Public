"""Explicit model diagnostics; no board data or credential persistence."""
import json
import re

from PySide6.QtCore import QObject, QTimer, QUrl, QUrlQuery, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from .llm_config import canonical_base

MAX_BODY = 4 * 1024 * 1024
MAX_MODELS = 2000
MAX_PAGES = 6
TIMEOUT = 12000
TOKEN = re.compile(r"[!-~]{1,4096}")
MODEL = re.compile(r"[!-~]{1,256}")
TEST_TEXT = "Reply OK."


def probe_request(base, protocol, key, model=None, cursor=None):
    base = canonical_base(base)
    if protocol not in ("openai", "anthropic") or len(base) > 1024 or not TOKEN.fullmatch(key):
        raise ValueError
    if model is None:
        suffix = "/models/user" if base == "https://openrouter.ai/api/v1" else "/models"
    else:
        if not MODEL.fullmatch(model):
            raise ValueError
        suffix = "/messages" if protocol == "anthropic" else "/chat/completions"
    url = QUrl(base + suffix, QUrl.ParsingMode.StrictMode)
    if not url.isValid():
        raise ValueError
    if model is None and protocol == "anthropic":
        query = QUrlQuery()
        query.addQueryItem("limit", "200")
        if cursor:
            if not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", cursor):
                raise ValueError
            query.addQueryItem("after_id", cursor)
        url.setQuery(query)
    request = QNetworkRequest(url)
    attrs = QNetworkRequest.Attribute
    request.setAttribute(attrs.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    for attr in (attrs.AuthenticationReuseAttribute, attrs.CookieLoadControlAttribute, attrs.CookieSaveControlAttribute):
        request.setAttribute(attr, QNetworkRequest.LoadControl.Manual)
    request.setTransferTimeout(TIMEOUT)
    request.setRawHeader(b"Accept", b"application/json")
    request.setRawHeader(b"Accept-Encoding", b"identity")
    if protocol == "anthropic":
        request.setRawHeader(b"x-api-key", key.encode("ascii"))
        request.setRawHeader(b"anthropic-version", b"2023-06-01")
    else:
        request.setRawHeader(b"Authorization", b"Bearer " + key.encode("ascii"))
    if model is None:
        return request, None
    cap = "max_completion_tokens" if url.host() == "api.openai.com" else "max_tokens"
    request.setRawHeader(b"Content-Type", b"application/json")
    return request, json.dumps({"model": model, cap: 64, "messages": [
        {"role": "user", "content": TEST_TEXT}
    ]}).encode("ascii")


def parse_models(data, key, protocol):
    if not isinstance(data, dict) or "error" in data or not isinstance(data.get("data"), list):
        raise ValueError
    def model_id(row):
        return row.get("id") if isinstance(row, dict) else None
    models = []
    for row in data["data"]:
        name = model_id(row)
        if isinstance(name, str) and MODEL.fullmatch(name) and name != key and not (len(key) >= 8 and key in name):
            models.append(name)
    cursor = None
    if protocol == "anthropic" and data.get("has_more") is True:
        cursor = data.get("last_id")
        if not isinstance(cursor, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", cursor) or key in cursor:
            raise ValueError
    return list(dict.fromkeys(models)), cursor


def is_model_reply(data, protocol):
    if not isinstance(data, dict) or "error" in data or data.get("type") == "error":
        return False
    if protocol == "anthropic":
        return isinstance(data.get("content"), list) and data.get("role") == "assistant"
    choices = data.get("choices")
    return isinstance(choices, list) and any(
        isinstance(choice, dict) and isinstance(choice.get("message"), dict)
        and choice["message"].get("role") == "assistant" for choice in choices)


def error_text(status, phase, network_error):
    if status in (401, 403):
        return f"HTTP {status}：API Key 无效或没有权限。"
    if status in (404, 405, 501) and phase == "list":
        return f"HTTP {status}：该地址没有开放模型列表，仍可手填模型 ID 后测试。"
    if status in (400, 404, 405, 422):
        return f"HTTP {status}：请核对 API 基地址、接口格式和模型 ID。"
    if status == 429:
        return "HTTP 429：请求受限，请检查限流、余额或用量额度。"
    if status == 402:
        return "HTTP 402：请检查 API 余额或账单。"
    if status and 300 <= status < 400:
        return "服务返回了重定向。为保护 API Key，未跟随；请填最终 API 基地址。"
    if status:
        return f"HTTP {status}：服务未接受请求。"
    if network_error == QNetworkReply.NetworkError.SslHandshakeFailedError:
        return "TLS 证书验证未通过，请检查服务地址和证书。"
    if network_error == QNetworkReply.NetworkError.TimeoutError:
        return "连接超时，请检查网络和地址。"
    return "连接失败，请检查服务地址、网络和服务是否启动。"


class ModelProbe(QObject):
    finished = Signal(str, object)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.net = QNetworkAccessManager(self)
        self.net.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self._fail("连接超时，请检查网络和地址。"))
        self.reply = None
        self._profile = None
        self._buffer = bytearray()
        self._models = {}
        self._cursors = set()

    @property
    def running(self):
        return self._profile is not None

    def start(self, base, protocol, key, model=None):
        self.cancel()
        request, body = probe_request(base, protocol, key, model)
        self._profile = (base, protocol, key, model)
        self.timer.start(TIMEOUT)
        self._send(request, body)

    def _send(self, request, body):
        self._buffer.clear()
        reply = self.net.get(request) if body is None else self.net.post(request, body)
        self.reply = reply
        reply.setReadBufferSize(MAX_BODY + 1)
        reply.readyRead.connect(lambda: self._read(reply))
        reply.finished.connect(lambda: self._done(reply))

    def _read(self, reply):
        if reply is not self.reply:
            return
        self._buffer.extend(bytes(reply.read(MAX_BODY + 1 - len(self._buffer))))
        if len(self._buffer) > MAX_BODY:
            self._fail("响应过大，已停止。可手填模型 ID 后测试。")

    def _done(self, reply):
        self._read(reply)
        if reply is not self.reply or self._profile is None:
            return
        self.reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        reply.deleteLater()
        base, protocol, key, model = self._profile
        phase = "list" if model is None else "test"
        if status != 200 or error != QNetworkReply.NetworkError.NoError:
            self._fail(error_text(status, phase, error))
            return
        try:
            data = json.loads(self._buffer)
            if model is None:
                models, cursor = parse_models(data, key, protocol)
                self._models.update(dict.fromkeys(models))
                if cursor and cursor in self._cursors:
                    raise ValueError
                partial = len(self._models) > MAX_MODELS or bool(cursor and len(self._cursors) >= MAX_PAGES - 1)
                if cursor and not partial:
                    self._cursors.add(cursor)
                    request, body = probe_request(base, protocol, key, None, cursor)
                    self._send(request, body)
                    return
                value = (list(self._models)[:MAX_MODELS], partial)
            elif is_model_reply(data, protocol):
                value = None
            else:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            self._fail("服务返回了无法识别的响应，请核对接口格式和模型。")
            return
        self.cancel()
        self.finished.emit(phase, value)

    def _fail(self, message):
        self.cancel()
        self.failed.emit(message)

    def cancel(self):
        self.timer.stop()
        self._profile = None
        self._buffer.clear()
        self._models.clear()
        self._cursors.clear()
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()
            reply.deleteLater()
