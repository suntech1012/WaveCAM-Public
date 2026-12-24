# PCBA 测试与后加工资料

通过 DFM 评审窗口的「导入本地 JSON」选择文件，然后点击「开始评审」。点击统一表中的实测行可定位。示例 pcba-post.example.json 只配合合成测试使用，导入会替换当前窗口的规则。保留原有本地规则时，可将 post 对象并入原规则 JSON。rules 为空时仅执行后加工项目。

所有图形均为同一 Gerber 原点的板顶视图绝对毫米坐标，底面也不得自行镜像。frame 必须为 board_top_mm，软件无法自动核实图纸是否已经对齐。side 可取 top 或 bottom。所有 polygon 为单个简单多边形的顶点列表，自动闭合。各列表中的 id 唯一，工具按 ref 唯一。

- points 指定探针中心 xy，也可由 X2 TestPad 自动识别。仅支持唯一铜闪光及负极性阻焊开窗。含钻孔、遮挡或冲突会拒判。test_side 可取 top、bottom、both。probe_mm 为正的探针直径。接触空间是以指定点为中心可容纳的圆直径。无法证明针床布线、网络覆盖或三维可达。
- cuts 中 kind 为 vcut、route 或 break。line 为连续折线，width_mm 可省略，省略时只测中心线。给定正宽度时使用圆端等宽扫掠，贯穿两面。离散邮票孔不能连成实切槽，不从普通板框推断分板路径。
- coat 为预期涂覆区域，keepout 为显式禁区，另纳入可确认的露铜测试点。计算同面涂覆并集与每个禁区的重叠面积及间距。零间距也可能仅为边界接触。面积在说明列，单位 mm²。
- obstacles 为返修障碍。tools 的 polygon 是该 ref 的实际工具平面包络，须与同面目标本体相交。导入 BOM 并明确装配状态，坐标 CSV 可使用下列格式。BodyHeightMM 为平面 Y 向尺寸，BoardCCWDeg 为板顶视图逆时针角度，范围 [0,360)。缺本体资料时不能计算工具或器件净距。

```csv
Designator,CenterXmm,CenterYmm,MountType,BodyWidthMM,BodyHeightMM,BoardCCWDeg,Side
R1,4,2,SMT,2,1,90,Top
R2,7,2,DIP,1,1,0,Top
```

limits 为可选最小毫米值，零或省略代表未配置。contact 为接触直径（与探针直径取较大值），pitch 为中心间距，gap 为露铜边距，edge 为露铜到板边，access 为露铜到本体，cut 为分板间距，coat 为禁涂间距，neighbour 为本体避让，rim 为本体到板边，tool 为工具净距。实测值不代表工艺验收，临界圆边、局部断铜和实际设备条件需复核。
