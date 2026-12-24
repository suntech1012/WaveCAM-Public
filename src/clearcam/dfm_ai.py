"""Opt-in geometry interpretation and shared single-request DFM transport."""
from collections import Counter
from dataclasses import dataclass, field
import json
import math
import re

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from .dfm import CLASS2, NAMES, REVIEW2, unique
from .llm_config import CredentialStore, PROVIDERS, canonical_base, credential_target

STATUSES = frozenset(("问题", "警示", "几何异常", "待复核", "未配置", "不适用", "达到名义阈值", "范围内未见异常"))
GRADES = frozenset(("Class 1", "Class 2", "Class 3", "未选等级", "本地采购规则"))
PRIORITY = {"几何异常": 0, "问题": 0, "警示": 1, "待复核": 2, "未配置": 3}
KINDS = frozenset(NAMES.values())
MAX_BYTES = 65536
TIMEOUT = 45000
GUIDANCE = (
    "你是 PCB 制造评审助手。只解释给定的 WaveCAM 名义几何预审摘要。"
    "使用简体中文纯文本，按一、优先处理；二、需补证据和问板厂的问题；三、供研发复制的整改说明组织。"
    "引用原表行号、实测与给定限值；不要臆造图层、位置、阈值、IPC 条款、标准合规结论或整改后的保证。"
    "把问题/警示、待复核、未配置区分开。限值缺失不能推断超限；没有告警不能说整板通过。"
    "摘要仅含代表项，不是整板结论。只建议人工核对步骤，不要求上传原文件，不执行或声称已联系他人。"
)


def _mm(value):
    if type(value) in (int, float) and math.isfinite(value) and abs(value) <= 100000:
        return round(value, 6)
    return None


def summarize(rows):
    """Only controlled labels, counts, representative numbers and local row indexes."""
    count = Counter()
    examples = {}
    grade = set()
    for i, row in enumerate(rows, 1):
        if len(row) != 12:
            continue
        status, kind = row[:2]
        if status not in STATUSES or kind not in KINDS:
            continue
        if row[11] in GRADES:
            grade.add(row[11])
        key = kind, status
        count[key] += 1
        if status in PRIORITY:
            value, limit = _mm(row[2]), _mm(row[3])
            gap = value - limit if value is not None and limit is not None else (value if value is not None else math.inf)
            detail = {"原表行": i, "类型": kind, "状态": status,
                      "实测mm": value, "限值mm": limit,
                      "可在本地定位": _mm(row[5]) is not None and _mm(row[6]) is not None}
            if kind == NAMES["ring"] and row[7] == CLASS2 and row[9] == "IPC 刚性板预审" and row[11] == "Class 2":
                # Extract only a computed scalar from our fixed diagnostic wording.
                match = re.fullmatch(re.escape(REVIEW2) +
                                     r"Gerber 名义破环角 ([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)°",
                                     row[8])
                if match:
                    angle = float(match[1])
                    if 0 <= angle <= 360:
                        detail.update(名义破环角度=round(angle, 6), 预审比较角度=90)
                        gap = 90 - angle
            candidate = (gap, i, detail)
            # Keep up to three most severe samples per category; never send raw coordinates.
            best = examples.setdefault(key, [])
            best.append(candidate)
            best.sort(key=lambda t:(t[0], t[1]))
            del best[3:]
    order = sorted(count, key=lambda k: (PRIORITY.get(k[1], 9), k))
    return {"口径": sorted(grade), "原表条目数": len(rows), "已汇总条目数": sum(count.values()),
            "分类统计": [{"类型": k, "状态": s, "条目数": count[k,s]} for k,s in order],
            "代表项": [x[2] for key in order for x in examples.get(key, ())][:24]}


@dataclass(frozen=True)
class Profile:
    label: str
    base: str
    protocol: str
    model: str
    key: str = field(repr=False)


def load_profile(settings):
    code = settings.value("llm/active", "", type=str)
    preset = PROVIDERS.get(code)
    if preset is None:
        raise ValueError
    prefix = f"llm/{code}/"
    base = canonical_base(settings.value(prefix + "base", preset.base, type=str))
    protocol = settings.value(prefix + "style", preset.style, type=str)
    model = settings.value(prefix + "model", "", type=str).strip()
    target = credential_target(code, base, protocol)
    key = CredentialStore().read(target)
    return Profile(preset.name, base, protocol, model, key or "")


def request_parts(profile, summary, *, guidance=GUIDANCE):
    base = canonical_base(profile.base)
    if (profile.protocol not in ("openai", "anthropic") or not re.fullmatch(r"[!-~]{1,4096}", profile.key)
            or not re.fullmatch(r"[!-~]{1,256}", profile.model) or len(base) > 1024):
        raise ValueError
    suffix = "/messages" if profile.protocol == "anthropic" else "/chat/completions"
    url = QUrl(base + suffix, QUrl.ParsingMode.StrictMode)
    if not url.isValid():
        raise ValueError
    req = QNetworkRequest(url)
    req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    for attr in (QNetworkRequest.Attribute.AuthenticationReuseAttribute, QNetworkRequest.Attribute.CookieLoadControlAttribute,
                 QNetworkRequest.Attribute.CookieSaveControlAttribute):
        req.setAttribute(attr, QNetworkRequest.LoadControl.Manual)
    req.setTransferTimeout(TIMEOUT)
    req.setRawHeader(b"Content-Type", b"application/json")
    req.setRawHeader(b"Accept-Encoding", b"identity")
    key = profile.key.encode("ascii")
    payload = dict(model=profile.model, max_tokens=2200)
    payload["messages"] = [{"role": "user", "content": summary}]
    if profile.protocol == "anthropic":
        req.setRawHeader(b"x-api-key", key)
        req.setRawHeader(b"anthropic-version", b"2023-06-01")
        payload["system"] = guidance
    else:
        req.setRawHeader(b"Authorization", b"Bearer " + key)
        payload["messages"].insert(0, {"role": "system", "content": guidance})
        if url.host() == "api.openai.com":
            payload["max_completion_tokens"] = payload.pop("max_tokens")
    return req, json.dumps(payload, ensure_ascii=False).encode("utf-8")


def response_text(raw, protocol, *, structured=False):
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError
    token = json.loads(raw, object_pairs_hook=unique if structured else None)
    if protocol == "anthropic":
        text = "\n".join(x["text"] for x in token["content"]
                         if x.get("type") == "text" and isinstance(x.get("text"), str))
    else:
        text = token["choices"][0]["message"]["content"]
    if not isinstance(text,str) or not text.strip():
        raise ValueError
    # Never turn a malformed structured reply into valid JSON by truncation.
    if structured and len(text) > 14000:
        raise ValueError
    return text.strip()[:14000]


class AiReviewDialog(QDialog):
    failure_text = "请求未成功或响应无法读取。请检查密钥、模型 ID 和服务地址。"
    waiting_text = "正在等待模型。关闭可停止等待，已经发送的摘要不能撤回。"

    def __init__(self, parent, send_text):
        super().__init__(parent)
        self.profile = self.reply = None
        self._pending = None
        self.buffer = bytearray()
        self.sent = False
        self.net = QNetworkAccessManager(self)
        self.net.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.timeout)
        self.target = QLabel()
        self.target.setTextFormat(Qt.TextFormat.PlainText)
        self.target.setWordWrap(True)
        self.target.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.controls = QHBoxLayout()
        self.send = QPushButton(send_text)
        self.close_btn = QPushButton("关闭")
        for button in (self.send, self.close_btn):
            button.setAutoDefault(False)
            button.setDefault(False)
            self.controls.addWidget(button)
        self.send.clicked.connect(self.submit)
        self.close_btn.clicked.connect(self.reject)
        self.send.setEnabled(False)

    def prepare(self, profile_loader, content, guidance):
        """Bind the preview to one exact destination and byte string, with no POST."""
        try:
            profile = profile_loader()
            req, body = request_parts(profile, content(profile.protocol), guidance=guidance)
            self.target.setText(f"接收方：{profile.label} · {req.url().toString()}\n模型 ID：{profile.model}")
            self.profile = profile
            self._pending = req, body
            self.send.setEnabled(True)
        except (ValueError, OSError, KeyError, TypeError, AttributeError):
            self.target.setText("请先到「更多 → 设置 → 模型」配置可用的 API 地址、模型 ID 和密钥。")

    def submit(self):
        if not self.send.isEnabled() or self._pending is None or self.sent:
            return
        req, body = self._pending
        self._pending = None
        self.sent = True
        self.send.setEnabled(False)
        self.status.setText(self.waiting_text)
        self.reply = self.net.post(req, body)
        self.reply.setReadBufferSize(MAX_BYTES + 1)
        self.reply.readyRead.connect(self.read)
        self.reply.finished.connect(self.finished_reply)
        self.deadline.start(TIMEOUT)

    def read(self):
        if self.reply is None:
            return
        self.buffer.extend(bytes(self.reply.read(MAX_BYTES + 1 - len(self.buffer))))
        if len(self.buffer) > MAX_BYTES:
            self.abort()
            self.status.setText("模型响应过长，已停止。")

    def finished_reply(self):
        self.read()
        if self.reply is None:
            return
        self.deadline.stop()
        r, self.reply = self.reply, None
        status = r.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        try:
            if r.error() != QNetworkReply.NetworkError.NoError or status != 200:
                raise ValueError
            self.display_response(bytes(self.buffer))
        except (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError):
            self.status.setText(self.failure_text)
        finally:
            r.deleteLater()
            self.profile = None
            self.buffer.clear()

    def abort(self):
        self.deadline.stop()
        r, self.reply = self.reply, None
        self._pending = None
        self.send.setEnabled(False)
        self.profile = None
        self.buffer.clear()
        if r is not None:
            r.abort()
            r.deleteLater()

    def timeout(self):
        self.abort()
        self.status.setText("模型请求超时，已停止。")

    def done(self, result):
        self.abort()
        super().done(result)


class DfmAiDialog(AiReviewDialog):
    def __init__(self, parent, rows, profile_loader):
        super().__init__(parent, "确认发送摘要")
        self.setWindowTitle("AI 解读 DFM 报告")
        self.resize(760, 700)
        self.summary = json.dumps(summarize(rows), ensure_ascii=False, indent=2)
        self.preview.setPlainText(self.summary)
        self.status.setText("模型解释供人工复核，不替代 DFM 规则结果或制造验收。")
        self.output.setPlaceholderText("解读与可复制的整改说明会显示在这里")
        self.copy = QPushButton("复制解读")
        self.copy.setAutoDefault(False)
        self.copy.setEnabled(False)
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        self.controls.insertWidget(1, self.copy)
        layout = QVBoxLayout(self)
        layout.addWidget(self.target)
        layout.addWidget(QLabel("将仅发送以下检查摘要及解读指令。不含板图、工程文件、图层名或坐标。"))
        layout.addWidget(self.preview)
        layout.addWidget(self.status)
        layout.addWidget(self.output)
        layout.addLayout(self.controls)
        self.prepare(profile_loader, lambda protocol: self.summary, GUIDANCE)

    def display_response(self, raw):
        text = response_text(raw, self.profile.protocol)
        self.output.setPlainText(text.replace(self.profile.key, "[已隐藏]"))
        self.copy.setEnabled(True)
        self.status.setText("AI 解读是草稿。请对照本地评审行复核，勿直接用作验收结论。")
