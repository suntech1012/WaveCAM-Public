"""WaveCAM's curated PCB/PCBA design-oriented scope, informed by public
Valor MDD/DFF/DFA/DFT descriptions. Not a Siemens rule list or IPC certification.
"""
LEGACY_MARKER="WaveCAM PCBA DFM 精简范围 v1"
MARKER="WaveCAM PCBA DFM 精简范围 v2"
LEGACY_CORE_IDS=frozenset(['4.1.4a', '4.1.4b', '4.1.4c', '4.1.4d', '4.1.5', '4.2.1', '4.3.1a', '4.3.1b', '4.3.1c', '4.3.2', '4.3.3a', '4.3.3b', '4.3.3c', '4.3.3d', '4.3.4a', '4.3.4b', '4.3.4c', '4.4.1a', '4.4.1b', '4.4.2', '4.4.3', '4.4.4', '4.6.2d', '4.6.2e', '4.6.2f', '4.7a', '4.7b', '4.16.1a', '4.16.1b', '4.16.2', '4.16.4', '4.16.6', '4.16.7', '4.16.8', '4.16.9', '4.16.10a', '4.16.10c', '4.16.10d', '4.16.10e', '4.16.10f', 'T21.01', 'T21.02', 'T21.03', 'T21.05', 'T21.06', 'T21.07', 'T21.09', 'T21.10', 'T21.14', 'T21.15', 'T21.19', 'T21.21', 'T21.30', 'T21.31', 'T21.32', 'T21.34', 'T21.40', 'T21.41'])
LEGACY_MODULES={'wave': ('波峰焊', ['4.2.4', '4.3.3e', '4.6.1', '4.6.2a', '4.6.2b', '4.6.2c', '4.6.2g', '4.6.3', '4.6.4']), 'coating': ('三防涂覆', ['4.8a', '4.8b', 'T21.44']), 'laser': ('镭雕', ['4.9', '4.16.10g']), 'bga': ('BGA', ['4.5.1', '4.5.2', '4.5.3', '4.5.4', '4.5.5', '4.5.6']), 'flex': ('柔性/刚挠板', ['4.12.1', '4.12.2', '4.12.3a', '4.12.3b', '4.12.4']), 'al': ('铝基板', ['4.13.1', '4.13.2a', '4.13.2b']), 'pressfit': ('压接', ['4.14.1', '4.14.2', '4.14.3', '4.14.4']), 'tht_reflow': ('通孔回流', ['4.2.2']), 'auto_insert': ('自动插件', ['4.2.3']), 'glue': ('点胶/驱动模块', ['4.10']), 'potting': ('灌封布局', ['4.11.2']), 'gold_finger': ('金手指', ['4.16.3']), 'net_mesh': ('网状开窗', ['4.16.5']), 'sot89': ('SOT-89指定案例', ['4.16.10b']), 'wire': ('线束', ['T21.08']), 'forming': ('引线成形', ['T21.25', 'T21.27'])}


# Product-specific design reviews remain available, but need affirmative evidence
# of applicability. Preserve every v1 item, including the complete default wave
# module; neither unknown scope nor absence of evidence counts as passing.
_MOVED={
    "panel":("生产拼板/分板布局",["4.1.4b","4.1.4c","4.1.4d","4.3.3c","4.3.3d","4.3.4c","T21.21"]),
    "test":("专用测试方案",["4.7a","4.7b"]),
    "power_metal":("金属外壳功率器件",["T21.10"]),
    "thermal_sensitive":("热源与电解电容",["T21.14"]),
    "large_mlcc":("大封装应力敏感电容",["T21.15"]),
    "fine_pitch_bga":("细间距或BGA表面处理",["T21.19"]),
    "wire":("线束/导线共孔",["T21.30"]),
    "fastener":("机械紧固/安装孔",["T21.32"]),
    "special_mount":("特殊安装姿态/非贴板THT",["T21.09","T21.34"]),
    "osp_combo":("OSP特殊工艺组合",["T21.40"]),
    "contact_resistance":("接触电阻区域",["T21.41"]),
    "high_current_pad":("受力/大电流焊盘",["4.16.4"]),
}
CORE_IDS=LEGACY_CORE_IDS-{i for _,items in _MOVED.values() for i in items}
MODULES={k:(v[0],list(v[1])) for k,v in LEGACY_MODULES.items()}
for k,(label,items) in _MOVED.items():
    old=MODULES.get(k)
    MODULES[k]=(label if old else label, (old[1] if old else [])+items)

def is_curated(catalog):
    return catalog.get("source") in (MARKER,LEGACY_MARKER)

def _flags(facts,evidence,board):
    from .dfm_full import process_facts
    from .dfm_scope_inventory import scope_flags
    ev=evidence or {};flags={}
    def combine(data):
        for k,v in data.items():
            if type(v) is bool:flags[k]=flags[k] or v if k in flags else v
    combine(ev.get("process",{}));combine(process_facts(facts));combine(scope_flags(ev))
    # Explicit positive CAD/source role can activate BGA even when another
    # declaration says no. Absence of role never proves absence.
    if board is not None and any(str(f.aperture.pad_function).replace("_","").upper()=="BGAPAD"
              for l in board.layers if l.kind in ("顶层线路","底层线路") for f in l.flashes):
        flags["bga"]=True
    if ev.get("cad_sot89_pads"):flags["sot89"]=True
    if flags.get("glue") is True or flags.get("drive_module") is True:flags["glue"]=True
    elif not (flags.get("glue") is False and flags.get("drive_module") is False):flags.pop("glue",None)
    return flags

def select_scope(catalog,facts,evidence=None,board=None,native_panel_pair=None):
    if not is_curated(catalog):return dict(rules=catalog["rules"],curated=False,active=[],inactive=[],unknown=[],default_pending=[])
    flags=_flags(facts,evidence,board)
    if isinstance(native_panel_pair,dict) and native_panel_pair.get("enabled") and native_panel_pair.get("transforms"):
        flags["panel"]=True
    if flags.get("fine_pitch") is True or flags.get("bga") is True:flags["fine_pitch_bga"]=True
    elif flags.get("fine_pitch") is False and flags.get("bga") is False:flags["fine_pitch_bga"]=False
    elif "fine_pitch_bga" in flags:flags.pop("fine_pitch_bga")
    legacy=catalog.get("source")==LEGACY_MARKER
    core=LEGACY_CORE_IDS if legacy else CORE_IDS
    modules=LEGACY_MODULES if legacy else MODULES
    ids=set(core);active=[];inactive=[];unknown=[];default_pending=[]
    for key,(label,rule_ids) in modules.items():
        entry=(label,len(rule_ids))
        value=flags.get(key)
        if value is True:ids.update(rule_ids);active.append(entry)
        elif value is False:inactive.append(entry)
        elif key=="wave":
            # User requests wave review in the default PCBA workflow.
            # Include the rules, never invent the soldering face/process.
            ids.update(rule_ids);default_pending.append(entry)
        else:unknown.append(entry)
    # Unexpected user-added rules in this catalog are never silently dropped.
    known=set(core)|{i for _,v in modules.values() for i in v}
    ids.update(r["id"] for r in catalog["rules"] if r["id"] not in known)
    return dict(rules=[r for r in catalog["rules"] if r["id"] in ids],
                curated=True,active=active,inactive=inactive,unknown=unknown,default_pending=default_pending)

def scope_note(s):
    if not s.get("curated"):return ""
    def names(entries):return "、".join(f"{label}({n})" for label,n in entries)
    return ("精简核心＋已确认适用专项。"
            +(f" 已启用 {names(s['active'])}。" if s["active"] else "")
            +(f" 默认列入 {names(s['default_pending'])}，实际工艺尚待确认。" if s.get("default_pending") else "")
            +(f" 已明确不适用 {names(s['inactive'])}。" if s["inactive"] else "")
            +(f" 待确认专项 {names(s['unknown'])}，尚未纳入本轮，非判定通过。" if s["unknown"] else "")
            +" 采购、生产操作与实物验收不属本清单。")
