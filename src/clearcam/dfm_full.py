"""Full checklist evidence enrichment; unknown applicability never means absent."""
from .dfm_company import Result, PENDING, CANDIDATE
PROCESS_FIELDS = {
    "small_smt":"0603及以下两端器件", "smt":"SMT贴装", "dip":"通孔插件", "tht_reflow":"通孔回流", "auto_insert":"自动插件",
    "bga":"BGA器件", "test":"ICT/FCT 或专用测试治具", "coating":"三防涂覆", "laser":"镭雕追溯",
    "glue":"点胶", "potting":"灌封", "pressfit":"压接", "wire":"线束/导线",
    "forming":"引线成形", "gold_finger":"金手指", "moisture":"潮敏器件",
    "power_metal":"金属外壳功率器件", "thermal_sensitive":"热源与电解电容", "large_mlcc":"大封装应力敏感电容", "fine_pitch":"细间距器件",
    "special_mount":"特殊安装姿态/非贴板THT", "osp_combo":"OSP特殊工艺组合", "contact_resistance":"接触电阻区域", "high_current_pad":"受力/大电流焊盘",
    "fastener":"机械紧固", "adhesive":"黏接剂", "net_mesh":"网状上锡开窗", "sot89":"SOT-89指定封装", "drive_module":"驱动模块需要点胶/设计约束", "mask_openings":"两面阻焊数据明确表示开窗",
}
# Gate on explicit scope strings, not rule ID alone. Unrecognized/revised rules remain pending.
SCOPES = {
    "拼板；推荐值不作硬性判废":"panel",
    "有生产拼板或镜像排布":"panel",
    "已选分板工艺":"panel",
    "采用通孔回流":"tht_reflow", "采用自动插件":"auto_insert",
    "采用波峰焊":"wave", "波峰焊":"wave", "波峰焊，限同一焊接面；按 SMT 高度分档":"wave",
    "波峰焊治具遮蔽槽孔":"wave",
    "0603 及以下器件":"small_smt", "有 SMT 器件":"smt", "使用 SMT 贴装定位":"smt",
    "有湿敏器件":"moisture","湿敏器件":"moisture","有潮敏塑封件":"moisture",
    "含 BGA":"bga", "通孔插件":"dip", "有插件":"dip", "相关通孔安装":"dip",
    "单面板插件":"dip","涉及插件焊接":"dip","涉及插件包封":"dip","涉及插件校正":"dip","涉及剪脚":"dip",
    "有测试方案":"test","有 ICT/FCT 或专用治具":"test",
    "采用三防涂覆":"coating","涂覆保护易损器件":"coating",
    "采用镭雕追溯":"laser","有二维码镭雕":"laser",
    "需灌胶":"potting","有灌封":"potting",
    "柔性板、刚挠板":"flex","有动态或静态弯折":"flex",
    "铝基板":"al","只用于对应铜厚的铝基板":"al","仅铝基板":"al",
    "采用压接":"pressfit", "有金手指":"gold_finger","有线束":"wire",
    "需成形":"forming","需弯曲成形":"forming",
    "有紧固件":"fastener","带机械紧固的器件":"fastener","有黏接剂":"adhesive",
    "采用网状上锡开窗":"net_mesh",
}
# Focus checks are supporting evidence, not a blanket approval of broader rules.
FOCUS = {
 "核对同类器件之间的间距":3,"核对不同类器件及 SMT 间距":3,
 "核对敏感器件到 V 割距离":7,"核对基准点配对、位置及局部基准":1,
 "核对 Mark 实心圆、空旷区及细间距例外":1,
 "核对 Mark 对象类型及命名":1,
 "核对丝印线宽、字高、可辨识与颜色":10,"核对丝印与暴露铜、焊盘和基准点净距":10,
 "核对极性、方向及元件遮挡丝印":9,"核对 DIP 焊点与 SMT 焊盘净距":8,
 "核对插件孔径与引脚线径":11,"核对孔径与孔环":12,
 "核对盗锡焊盘位置及连锡风险":13,"核对测试点可达、布局与探针避让":4,
 "核对禁止涂覆区域":5,"核对二维码镭雕区域和阻碍":2,
 "核对热焊盘构造与连接":14,"核对丝印是否覆盖焊盘":10,
 "防止孔距不匹配时强行成形":15,"核对非接地焊盘内未塞过孔":6,
}
def process_facts(facts):
    flags=dict(facts.process)
    if facts.wave_side in ("顶层","底层","无"):flags["wave"]=facts.wave_side!="无"
    if facts.split in ("V 割","铣槽/锣板","不拼板"):flags["panel"]=facts.split!="不拼板"
    if facts.structure in ("刚性单板","FPC","刚挠结合"):flags["flex"]=facts.structure!="刚性单板"
    if facts.material in ("非铝基板","铝基板"):flags["al"]=facts.material=="铝基板"
    return flags

def enrich_review(board, rows, facts, profile=None, evidence=None, *, silk_limit=None,clause_profile=None,native_pin_maps=None,native_smd_inventory=None,strict_catalog=False,native_panel_pair=None,catalog_source=None,native_bom_scope=None,thresholds=None):
    flags={k:v for k,v in (evidence or {}).get("process",{}).items()
           if k in set(PROCESS_FIELDS)|{"wave","panel","flex","al"} and type(v) is bool}
    # Conflicting declarations cannot establish absence. An affirmative
    # declaration defeats a negative until the user resolves the discrepancy.
    for key,value in process_facts(facts).items():
        if type(value) is not bool:continue
        flags[key] = flags[key] or value if key in flags else value
    # Per-trait proof: a missing height or width cannot erase a known
    # physical package/installation type; incomplete evidence cannot prove absence.
    ev=evidence or {}
    from .dfm_scope_inventory import scope_flags
    for key,value in scope_flags(ev).items():
        flags[key]=flags[key] or value if key in flags else value
    if native_panel_pair and native_panel_pair.get("enabled") and native_panel_pair.get("transforms"):
        flags["panel"]=True
    measured={}
    from .dfm_focus import Snapshot
    snapshot=Snapshot(board) if board.layers and not board.preview_only_reason else None
    # Exact X2 identities can supply pad mapping without a separately authored
    # mapping file. Explicit imported mappings take precedence; no guesses.
    if snapshot is not None and (evidence or {}).get("components") and not (evidence or {}).get("smd_pads"):
        from .dfm_pinmap import x2_pad_map,native_smd_pad_map
        if native_pin_maps:
            mapped,complete=native_smd_pad_map(snapshot,evidence or {},native_pin_maps)
        else:
            mapped,complete=x2_pad_map(snapshot,evidence or {})
        if mapped:
            evidence=dict(evidence or {})
            evidence["smd_pads"]=mapped
            evidence["coverage"]=dict(evidence.get("coverage",{}),smd_pads=complete)
    # Only verified, complete silk/copper/mask surfaces may be used as exact
    # geometric coverage. Partial or unsupported geometry never becomes a pass.
    silk=None;silk_proof={}
    if board.layers and not board.preview_only_reason and any(i["check"]=="silk" for i,_ in rows):
        try:
            silk=silk_gap(board,snapshot=snapshot,mask_confirmed=flags.get("mask_openings") is True,proof=silk_proof)
        except (ValueError,TypeError,KeyError,ArithmeticError):
            pass
    if profile and board.layers and not board.preview_only_reason:
        from .dfm_focus import review_focus
        ev=dict(evidence or {})
        proc=dict(ev.get("process",{}))
        for k in ("wave","coating"):
            if k in flags:proc[k]=flags[k]
        if facts.wave_side in ("顶层","底层"):proc["wave_side"]="top" if facts.wave_side=="顶层" else "bottom"
        ev["process"]=proc
        try:
            measured={f.key:f for f in review_focus(board,profile,ev,snapshot=snapshot)}
        except (ValueError,TypeError,KeyError,ArithmeticError):
            pass
    pad_legend=None
    if snapshot is not None and any(i.get("id")=="T21.02" and i["title"].startswith("核对丝印是否覆盖焊盘") for i,_ in rows):
        from .dfm_legend_pad import direct_legend_pad_violation
        pad_legend=direct_legend_pad_violation(snapshot)
    native_via=None
    if snapshot is not None and native_smd_inventory and any(i.get("id")=="T21.06" for i,_ in rows):
        from .dfm_native_via_envelope import result as via_envelope_result
        native_via=via_envelope_result(snapshot,native_smd_inventory)
    from .dfm_scope_profile import MARKER
    from .dfm_atomic_review import AtomicReview
    atomic = AtomicReview(board, snapshot, facts, evidence or {}, clause_profile, native_smd_inventory) if catalog_source == MARKER else None
    land_cache = {}
    out=[]
    for item,res in rows:
        key=SCOPES.get(item["scope"])
        t21=(item.get("id")=="T21.01" and item["scope"]=="0603 及以下器件"
             and item["title"]=="核对小规格器件两端焊盘对称性")
        native_t21=t21 and "t21_scope" in (native_smd_inventory or {})
        if native_t21:
            from .dfm_t21_symmetry import nominal_result
            res=nominal_result(snapshot,native_smd_inventory,native_pin_maps,evidence or {},flags.get(key))
        elif t21 and native_bom_scope and not native_smd_inventory:
            from .dfm_t21_bom_source import result as bom_result
            res=bom_result(snapshot,native_bom_scope,evidence or {},flags.get(key))
        elif item["scope"]=="有导线、插件" and flags.get("wire") is False and flags.get("dip") is False:
            res=Result("条件不适用","当前板已明确确认无导线且无插件；不依赖缺资料推断。")
        elif key and flags.get(key) is False:
            label=PROCESS_FIELDS.get(key,{"wave":"波峰焊","panel":"生产拼板","flex":"挠性结构","al":"铝基板"}.get(key,key))
            origin=(f" 采用已确认工艺路线模板：{facts.route_profile_label}。" if
                    facts.route_profile_label and key in facts.route_profile_keys else "")
            res=Result("条件不适用",f"当前板已明确确认无{label}；未假设缺失数据代表不适用。"+origin)
        elif item.get("id")=="4.1.4a" and item["title"].startswith("核对单板形状") and snapshot is not None:
            from .dfm_outline_evidence import outline_evidence
            q=outline_evidence(snapshot)
            if q is not None:res=q
            # Precisely scoped design-only evidence; a broad or altered catalog
            # item, repaired profile, uncertain source or disagreement remains open.
            if (item.get("title")=="核对单板形状、结构和制造边界" and item.get("scope")=="所有 PCB"
                    and item.get("evidence")=="已确认板框、外形图" and native_smd_inventory):
                from .dfm_cad_profile import prove_design_profile,profile_result
                proof=prove_design_profile(snapshot,native_smd_inventory,evidence)
                if proof is not None:res=profile_result(proof)
        elif (native_panel_pair and native_panel_pair.get("enabled") and native_panel_pair.get("transforms")
                and item.get("id") in ("4.1.4b","4.3.4c")):
            from .dfm_panel_pair import panel_rule
            q=panel_rule(native_panel_pair,item["id"])
            if q is not None:res=q
        elif item["check"]=="thin_vcut" and facts.split=="不拼板" and native_panel_pair and native_panel_pair.get("enabled"):
            res=Result("待补证据","已确认拼板资料与不拼板条件冲突，需重新确认分板方式。")
        elif item["check"]=="thin_vcut" and facts.split in ("铣槽/锣板","不拼板"):
            res=Result("条件不适用","已明确不采用 V 割。")
        elif item["check"]=="thin_vcut" and res.status=="初筛未触发":
            res=Result("规则判定符合",res.note,res.xy,res.measured,res.limit)
        elif item["check"]=="via_min" and res.status=="初筛未触发":
            # The upstream check requires the confirmed dedicated finished via
            # layer, explicit plating, complete round holes and exact table tier.
            res=Result("规则判定符合",res.note,res.xy,res.measured,res.limit)
        elif (item.get("id")=="4.6.2f" and item["scope"]=="单面板插件" and snapshot is not None
              and not (atomic and atomic.handles(item)) and item["title"].startswith("核对单面板插件孔和焊盘")):
            from .dfm_applicability import multilayer_proof
            r=multilayer_proof(snapshot)
            if r is not None:res=r
        elif (not clause_profile and item.get("id")=="4.16.10f" and item["title"].startswith("核对 PTH 与 NPTH 属性及 NPTH 铜盘")
                and snapshot is not None):
            from .dfm_npth_source import npth_source_result
            r=npth_source_result(board)
            if r is not None:res=r
        elif (item.get("id")=="4.16.10e" and item["title"]=="核对 SMD 焊盘属性"
                and item["scope"]=="有 SMD" and board.reported_odb_smd is not None and not (evidence or {}).get("cad_smd_pads")):
            from .odb_smd_attributes import result as odb_smd_result
            r=odb_smd_result(board)
            if r is not None:res=r
        elif (item.get("id")=="4.16.10e" and item["title"].startswith("核对 SMD 焊盘属性")
                and item["scope"]=="有 SMD" and snapshot is not None and not (evidence or {}).get("cad_smd_pads")):
            from .dfm_native_smd import native_smd_result
            r=native_smd_result(snapshot,native_smd_inventory)
            if r is not None:res=r
        elif item.get("id")=="4.16.2" and item["title"].startswith("核对普通焊盘尺寸") and snapshot is not None:
            from .dfm_pad_master import measure_master
            from .dfm_pad_nominal import measure_component_pads,native_land_dimensions
            master=measure_master(snapshot)
            maps=native_pin_maps or native_land_dimensions(snapshot,native_smd_inventory)
            r=measure_component_pads(snapshot,maps)
            if master is not None and master.measured and r is not None:
                res=Result(r.status,r.note+"；"+master.note,r.xy or master.xy,r.measured,r.limit)
            elif r is not None:res=r
            elif master is not None:res=master
        elif t21 and snapshot is not None:
            from .dfm_pinmap import small_pad_symmetry
            r=small_pad_symmetry(snapshot,evidence or {})
            if r is not None:res=r
        elif (item.get("id")=="T21.06" and item["title"].startswith("核对非接地焊盘内未塞过孔")
                and item["scope"]=="焊盘中设过孔" and native_via is not None):
            res=native_via
        elif (item.get("id")=="T21.02" and item["title"].startswith("核对丝印是否覆盖焊盘")
                and item["scope"]=="有丝印及同面焊盘" and pad_legend is not None):
            res=pad_legend
        elif item["check"]=="silk" and silk:
            d,where,complete,count,error=silk
            limit=0.0 if item["title"].startswith("核对丝印是否覆盖焊盘") else silk_limit
            measured_value=f"{d:.3f} mm"
            required=f"{limit:g} mm" if limit is not None else None
            # A single trusted face is sufficient to prove violation of
            # the original exposed-copper spacing requirement. Other missing
            # faces cannot undo the positive observation, but cannot pass.
            proven=silk_proof.get("best")
            exact_clause=(item.get("id")=="4.4.1b" and item["title"].startswith("核对丝印与暴露铜") and item.get("scope")=="同面正片图层可核时")
            if exact_clause and proven and limit is not None and proven["gap"]+proven["margin"]<limit-1e-8:
                p=proven
                area=f"；交叠面积 {p['area']:.4f} mm²（保守内核 {p['robust_area']:.4f} mm²）" if p["robust_area"]>0 else ""
                note=(f"{p['side']}同面铜、阻焊开窗、丝印解析完整且极性明确。"
                      f"名义露铜净距 {p['gap']:.3f} mm，计入 {p['margin']:.4f} mm 保守误差后仍低于 {limit:g} mm"
                      +area+"；此为设计Gerber不符合，建议调整丝印或与PCB厂确认处理，不等同实物缺陷。")
                res=Result("规则判定不符合",note,p["xy"],f"{p['gap']:.3f} mm",required)
            elif complete and limit is not None and d>limit+error+1e-8:
                # Testing against ALL remaining exposed copper is stronger than
                # testing only identified pads. This is a nominal geometry pass,
                # not a claim about physical soldermask registration.
                empty=tuple(silk_proof.get("explicit_empty_legend",()))
                scope_note=("明确空丝印面无需检查交叠（"+"/".join(empty)+"）；" if empty else "")
                res=Result("规则判定符合",f"{scope_note}已核验丝印到真实露铜面最小净距 {d:.3f} mm，限值 {limit:g} mm；解析及阻焊开窗口径完整，名义几何通过。",where,measured_value,required)
            elif d<1e-8 or limit is not None and d+error<limit:
                res=Result(CANDIDATE,f"丝印与露铜面净距 {d:.3f} mm；检查 {count} 个铜面候选。需核对实际开窗、焊盘属性及制造偏差。",where,measured_value,required)
            elif res.status==CANDIDATE:
                res=Result(res.status,res.note,res.xy or where,measured_value,required)
            else:
                res=Result("已实测·待补证据",f"丝印到露铜面最小净距 {d:.3f} mm；解析/开窗证据或临界值仍待核对。",where,measured_value,required)
        elif res.status not in ("条件不适用","本条件不适用"):
            f=next((measured[n] for prefix,n in FOCUS.items() if item["title"].startswith(prefix) and n in measured),None)
            if f and f.status not in ("不适用","待补资料"):
                note=res.note+"；重点规则几何证据："+f.detail
                if f.missing:note+="；待补："+ "、".join(f.missing)
                status=res.status
                if status==PENDING:status="已实测·待补证据"
                # A focused rule uses different applicability/thresholds; no automatic
                # escalation to violation or closure of the original wider requirement.
                res=Result(status,note,res.xy or f.xy,f.measurement,f.limit)
        if atomic and atomic.handles(item):
            res=atomic.evaluate(item,res)
        elif clause_profile:
            from .dfm_clause_checks import enrich_clause
            res=enrich_clause(item,res,board,facts,clause_profile,evidence,snapshot)
            if (snapshot and thresholds and
                    (item.get("id"), item["title"]) in {
                        ("4.6.2b", "核对 DIP 焊点与 SMT 焊盘净距（表9）"),
                        ("4.6.2e", "核对孔径与孔环（表11）"),
                        ("T21.06", "核对非接地焊盘内未塞过孔")}):
                from .dfm_land_holes import supplement
                res=supplement(snapshot,item,res,clause_profile["values"],facts,thresholds,land_cache)
        from .dfm_ai_evidence import pending_review
        res=pending_review(item,res,evidence)
        # Missing data and missing implementation are distinct. Keep every
        # original row visible and count either as an unresolved requirement.
        if (strict_catalog or len(rows)>=100) and not t21 and not res.atomic and not item.get("check") and res.status==PENDING and not any(
                item["title"].startswith(prefix) for prefix in FOCUS):
            res=Result("算法待实现/专项确认","该完整条款尚无独立自动判定算法；即使补齐资料也不能默认通过。原需证据："+str(item["evidence"])+"；"+res.note)
        if atomic and not res.atomic:
            res=atomic.requests(item,res)
        out.append((item,res))
    return out

def silk_gap(board,*,snapshot=None,mask_confirmed=False,proof=None):
    from .dfm_focus import Snapshot
    from shapely import STRtree
    from shapely.ops import unary_union,nearest_points
    from shapely.errors import GEOSException
    snap=snapshot or Snapshot(board);best=None;complete=True;count=0;max_error=0.0
    try:
        for side in ("top","bottom"):
            cu,mask,ink=[snap.face(side,k) for k in ("线路","阻焊","丝印")]
            # A strictly recognized, explicitly empty source legend means no
            # ink can intersect any pad on that face. Missing/ambiguous legend
            # is not empty. A later nonempty conflicting face cannot skip.
            if side in board.explicit_empty_legend and ink.layer is None and not ink.shapes:
                if proof is not None:proof.setdefault("explicit_empty_legend",[]).append(side)
                continue
            # X2 explicitly declares negative soldermask artwork (openings).
            # Legacy Gerber needs confirmed interpretation once per product.
            declared=bool(mask.layer and (mask.layer.file_polarity=="negative" or
                          mask_confirmed and mask.layer.file_polarity==""))
            # Copper and legend must represent material rather than absence.
            conventional=all(g.layer and g.layer.file_polarity in ("","positive") for g in (cu,ink))
            trusted=declared and all(g.complete and g.layer for g in (cu,mask,ink)) and all(g.layer.file_polarity=="positive" for g in (cu,ink))
            complete=complete and declared and conventional and all(g.complete for g in (cu,mask,ink))
            if not all(g.shapes for g in (cu,mask,ink)):
                complete=False;continue
            # Heavy Boolean/circular approximation must not silently enable pass.
            error=cu.approximation_mm+mask.approximation_mm+ink.approximation_mm
            max_error=max(max_error,2*error)
            windows=[g for g,_ in mask.shapes];tree=STRtree(windows)
            inks=[g for g,_ in ink.shapes];ink_tree=STRtree(inks)
            for surface,obj in cu.shapes:
                ids=tree.query(surface,predicate="intersects")
                if not len(ids):continue
                exposed=surface.intersection(unary_union([windows[int(i)] for i in ids]))
                if exposed.is_empty or exposed.area<=0:continue
                count+=1
                nearest=inks[int(ink_tree.nearest(exposed))]
                d=exposed.distance(nearest)
                if best is None or d<best[0]:
                    q,_=nearest_points(exposed,nearest)
                    best=(d,(q.x,q.y))
                # Only evaluate positive proof for the best fully verified
                # face/pair. When two overlap, prefer a robust positive area.
                if proof is not None and trusted:
                    old=proof.get("best")
                    margin=max(.0001,2*error)
                    if old is None or d+margin<old["gap"]+old["margin"] or (d<1e-8 and old["gap"]<1e-8 and abs(margin-old["margin"])<1e-10 and old["robust_area"]==0):
                        q,_=nearest_points(exposed,nearest)
                        area=robust_area=0.
                        if d<1e-8:
                            hits=ink_tree.query(exposed,predicate="intersects")
                            if len(hits):
                                inter=exposed.intersection(unary_union([inks[int(i)] for i in hits]))
                                robust=inter.buffer(-margin)
                                if not robust.is_empty and robust.area>1e-9:
                                    q=robust.representative_point();area=float(inter.area);robust_area=float(robust.area)
                        proof["best"]={"gap":float(d),"xy":(q.x,q.y),"side":side,"margin":margin,"area":area,"robust_area":robust_area}
        return (*best,complete,count,max_error) if best else None
    except (GEOSException, ValueError, ArithmeticError):
        if proof is not None:proof.clear()
        return None
