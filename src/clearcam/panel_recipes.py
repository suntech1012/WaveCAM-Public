"""Local process recipes. Never persist panel layout or hand-picked coordinates."""
import json
from math import isfinite
from PySide6.QtCore import QSignalBlocker, QSettings
from PySide6.QtWidgets import QComboBox, QPushButton, QInputDialog, QMenu, QHBoxLayout

KEY = "panel/processRecipesV1"
FIELDS = "rail_width router_dia mb_dia mb_space mb_count groups tab_shift solid_tab route_clearance tooling_dia fiducial_dia mask_outer mouse_bite".split()


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("重复字段")
    return result


class Recipes:
    def __init__(self, dialog, settings, layout):
        self.d = dialog
        self.settings = settings
        self.controls = {k:getattr(dialog,k) for k in FIELDS}
        self.auto = self.values()
        self.items = {}
        self.default = ""
        self.combo = QComboBox()
        self.combo.setAccessibleName("工艺预设")
        self.combo.setToolTip("只应用工艺参数，保留当前排布和手选位置")
        self.combo.activated.connect(self.select)
        self.manage = QPushButton("管理")
        menu = QMenu(self.manage)
        menu.addAction("另存为公司 / 板厂预设…",self.save)
        menu.addAction("将所选设为启动默认",self.pin)
        menu.addAction("删除所选预设",self.delete)
        self.manage.setMenu(menu)
        row = QHBoxLayout()
        row.addWidget(self.combo,1)
        row.addWidget(self.manage)
        layout.addLayout(row)
        self.refresh()

    def values(self):
        return {k:(w.isChecked() if k=="mouse_bite" else w.value()) for k,w in self.controls.items()}

    def validate(self, data):
        if type(data)!=dict or data.keys()!=self.auto.keys():
            raise ValueError("预设字段不完整")
        for k,v in data.items():
            w = self.controls[k]
            if type(v)!=type(self.auto[k]):
                raise ValueError("预设类型错误")
            if k!="mouse_bite" and (not w.minimum()<=v<=w.maximum() or not isfinite(v)
                                    or round(v,w.decimals() if hasattr(w,"decimals") else 0)!=v):
                raise ValueError("预设数值不合法")
        if (data["mask_outer"]<data["fiducial_dia"] or
                data["mb_space"]-data["mb_dia"]<.1-1e-8):
            raise ValueError("请检查 Mark 开窗及孔间实材")

    def read(self):
        raw = self.settings.value(KEY,"")
        if raw=="":
            return {}, ""
        if type(raw)!=str or len(raw)>65536:
            raise ValueError("预设格式错误")
        obj = json.loads(raw, object_pairs_hook=unique)
        if type(obj)!=dict or set(obj)!={"items","default"}:
            raise ValueError("预设结构错误")
        items,name = obj["items"],obj["default"]
        if type(items)!=dict or len(items)>64 or type(name)!=str or (name and name not in items):
            raise ValueError("默认预设无效")
        for key,data in items.items():
            if not key or not key.isprintable() or key.strip()!=key or len(key)>32:
                raise ValueError("预设名称无效")
            self.validate(data)
        return items,name

    def refresh(self):
        self.combo.clear()
        self.combo.addItem("自动推荐", "")
        for key in sorted(self.items):
            self.combo.addItem(("★ " if key==self.default else "")+"本机 · "+key,key)
        self.combo.addItem("当前自定义",None)
        self.sync()

    def sync(self):
        data = self.values()
        key = self.combo.currentData()
        if key and self.items.get(key)==data:
            return
        key = "" if data==self.auto else next((k for k,v in self.items.items() if v==data),None)
        self.combo.setCurrentIndex(self.combo.findData(key) if key is not None else self.combo.count()-1)

    def start(self):
        try:
            self.items,self.default = self.read()
            self.refresh()
            if self.default:
                self.select(self.combo.findData(self.default))
        except (ValueError,RecursionError):
            self.d._bridge_feedback("本机预设损坏，未加载")

    def write(self,items,default):
        try:
            if self.read()!=(self.items,self.default):
                raise ValueError
            if len(items)>64:
                raise ValueError
            self.settings.setValue(KEY,json.dumps(dict(items=items,default=default),ensure_ascii=False))
            self.settings.sync()
            if self.settings.status()!=QSettings.Status.NoError or self.read()!=(items,default):
                raise ValueError
        except (ValueError,RecursionError):
            self.d._bridge_feedback("本机预设有冲突或无法保存，请检查后重新打开")
            return False
        self.items,self.default = items,default
        self.refresh()
        return True

    def save(self):
        name,ok = QInputDialog.getText(self.d,"本机工艺预设","公司或板厂名称")
        if not ok:
            return
        name = name.strip()
        if not name or len(name)>32 or not name.isprintable() or name in self.items:
            self.d._bridge_feedback("请输入新名称，最多 32 字")
            return
        data = self.values()
        try:
            self.validate(data)
        except ValueError as e:
            self.d._bridge_feedback(str(e))
            return
        if self.write({**self.items,name:data},self.default):
            self.combo.setCurrentIndex(self.combo.findData(name))

    def pin(self):
        name = self.combo.currentData()
        if name is not None and self.write(self.items,name):
            self.combo.setCurrentIndex(self.combo.findData(name))

    def delete(self):
        key = self.combo.currentData()
        if key:
            self.write({k:v for k,v in self.items.items() if k!=key},
                       "" if self.default==key else self.default)

    def assign(self,data):
        for k,w in self.controls.items():
            with QSignalBlocker(w):
                if k=="mouse_bite":
                    w.setChecked(data[k])
                else:
                    w.setValue(data[k])

    def select(self,index):
        old = self.values()
        key = self.combo.itemData(index)
        if key is None:
            self.sync()
            return
        try:
            if key and self.read()[0]!=self.items:
                raise ValueError("预设已改变，请重新打开")
            data = self.items[key] if key else self.auto
            self.validate(data)
            d = self.d
            if (d._manual_bridges or d._edge_picks) and any(
                    old[k]!=data[k] for k in ("mouse_bite","solid_tab","mb_count","mb_dia","mb_space","groups","tab_shift")):
                raise ValueError("请先确认手动桥，预设未应用")
            if d._feature_moves and any(old[k]!=data[k] for k in ("rail_width","tooling_dia","fiducial_dia","mask_outer")):
                raise ValueError("请先确认手动 Mark / 定位孔，预设未应用")
            self.assign(data)
            params = d._params()
            plan = d.schematic.plan_for(params)
            reason = d._export_reason(plan,params)
            if reason:
                raise ValueError(reason)
        except (ValueError,RecursionError) as error:
            self.assign(old)
            self.sync()
            self.d._bridge_feedback(str(error))
            return
        d._on_change()
