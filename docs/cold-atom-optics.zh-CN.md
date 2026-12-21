# 冷原子平台怎样决定光路

读图时把器件名字暂时盖住。沿每条光路问三件事。光要到哪里，什么量要独立改变，改变时什么必须保持？下面是[工程规范](../plugins/hksop-optics/hksop/standards/engineering/operation.md)的对照材料。最后一列是从实验约束提出的设计问题，均不作为固定器件清单。

## 三组能区分设计的对照

**同样是六个传播方向。** Hedges 的 Sr 装置把两色合束后分三轴并回射。Benedicto-Orenes 的 Rb 装置把三份光分别送入一分二保偏光纤。Pyle 则在科学台上把每轴再分成对向两束并分别平衡。若回光须独立关断，直接回射会耦合两个方向。若只关心共同波形与合格的往返偏振，六个独立输入可能徒增对准成本。先确定能否共用，再确定纤芯数量。

**同样是一套波片。** Zhou 分别用半波片分配功率和匹配入纤偏振。Hesse 还用它匹配声光偏转器的衍射条件。Edge 在实验循环里切换偶极阱与晶格的功率去向。Trautmann 的实验把偏振本身作为运行变量。决定驱动方式的是调节任务、它发生的时间和可接受的残差。

**同样是稳光。** Höhn 在偏振净化后、末端调圆偏前取样。Heck 在高功率光纤之后探测。若探测量为 $D=k(\mathbf{s})P$，改变偏振 $\mathbf{s}$ 也可能改变灵敏度 $k$。反馈保持 $D$ 不变时，真实功率 $P$ 仍可能变化。移到稳定的偏振平面能减小该误差，但探头之后的损耗仍不可见。要稳哪一面的功率，就核对探头能否代表那一面。

## 论文读图索引

选取 20 篇博士论文的装置、方法与附录相关页，其中 15 篇为 2022–2026 年。年份按题签、扉页或答辩日期，Franzen 题签 2022 年、答辩 2023 年。页码为 PDF 阅读器页序，图号按原文。多篇来自同一实验室或同一平台的不同阶段，不用篇数估计行业比例。图中没标电机时，不据图推断手动或电动。

| 博士论文及定位 | 实验任务 | 作者记录的实现 | 搜索时该问什么 |
| --- | --- | --- | --- |
| [Maximilian Ammenwerth · 2026](https://edoc.ub.uni-muenchen.de/36746/6/Ammenwerth_Maximilian.pdf#page=41) · 图 3.1、3.2，PDF 41–43 | Sr 多光子相干操作 | 四台激光锁到同一频率梳，分路控制强度与相位后，679、688、689、707 nm 共用一根保偏光纤。钟光另按每次实验更新声光调制器的射频来补偿漂移。 | 哪些量必须共用基准，哪些需要逐次改设定？ |
| [Alexander C. Hesse · 2025](https://edoc.ub.uni-muenchen.de/36367/1/Hesse_Alexander_Christian.pdf#page=39) · 图 3.3，PDF 39–40 | 1064 nm 光镊 | 前端半波片与 PBS 清理偏振。另取样给环内、环外探测器，后面的半波片匹配 AOD 入射偏振。傅里叶面滤除多余级次。 | 同样是半波片，哪一个目标真的随实验改变？稳光探头能看到 AOD 之后的损失吗？ |
| [Mingjiamei Zhang · 2025](https://ultracold.uchicago.edu/sites/default/files/thesis/Thesis_MingjiameiZhang_20250708_final.pdf#page=75) · 图 5.2，PDF 75 | Cs 三臂光晶格 | 同一出纤分到三臂，各臂有对准和偏振调节，长度尽量接近以降低热胀引起的相对相位漂移。 | 缩短全板光程和压低臂间相位差，哪一个更影响实验？ |
| [Luca Guariento · 2025](https://quantumgases.lens.unifi.it/theses/thesis_guariento_phd.pdf#page=128) · 图 5.19，PDF 127–129 | Sr 蓝光台 | 减速、二维与三维俘获、光谱、两种成像分担 461 nm 光。减速支路为保功率选择单程，光谱与成像走双程。 | 能否先改共同频率基准，再用更少的衍射次数取得所需失谐？ |
| [Charles Etienne Staub · 2024](https://edoc.ub.uni-muenchen.de/34813/1/Staub_Etienne.pdf#page=41) · 图 2.7、2.8、2.16，PDF 41–42、53 | Yb 光晶格与光镊 | 399 nm 按功能安排频移和关断。2D MOT 光到了腔边才扩束、分两路并作柱面整形。556 nm 的四条 MOT 臂分别配双程 AOM。 | 同一个平台上的不同波长分别要独立控制什么？ |
| [Tim O. Höhn · 2024](https://edoc.ub.uni-muenchen.de/34662/1/Hoehn_Tim.pdf#page=61) · 图 2.5、2.6，PDF 59、61–62 | Yb 量子模拟器 | 中间构型的 556 nm MOT 走三轴回射。先用半波片与 PBS 净化偏振，再取约 3% 稳光，之后用四分之一波片调整圆偏振。 | 回路把哪两个方向联动了，实验是否允许这种联动？ |
| [Sheng Zhou · 2024](https://strontiumbec.com/StrontiumLab/Theses/Sheng_Zhou_PhD_thesis.pdf#page=139) · 图 4.35、4.36，PDF 139–140 | Sr 连续光源 | 按注入锁定放大与分配、声光移频与调制等功能分板。正文分别说明分配功率和入纤偏振保持两种半波片。 | 哪些功能适合封装成同一种模块，哪些控制量必须分开保留？ |
| [Jonathan I. Trisnadi · 2023](https://ultracold.uchicago.edu/sites/default/files/thesis/JonathanTrisnadi_PhDThesis.pdf#page=81) · 图 4.8，PDF 79–81 | 移动晶格输运 | 同一路光往返两只 AOM。一只固定，另一只变频，取相反级次后回光相对移频为 −2δ(t)。 | 重复遇到同一器件时，频移符号、次数和同一个控制 ID 是否正确？ |
| [Tobias Franzen · 2022/23](https://docserv.uni-duesseldorf.de/servlets/DerivateServlet/Derivate-67654/Dissertation%20Tobias%20Franzen.pdf#page=64) · 图 4.7、4.8，PDF 64–65 | Rb–Yb 双物种平台 | Yb 绿光出纤后先净化偏振以保持相对分配，用镜后漏光做强度反馈。结合光学厚度和末阶段所需方向选三臂回射。 | 若控制的是总量，哪些相对漂移会逃过探头？ |
| [Irene Goti · 2023](https://iris.polito.it/retrieve/0d43aafc-7308-48e6-b091-203b9aca0270/PhDThesisGoti.pdf#page=29) · 图 2.4，PDF 29–30 | Yb 光晶格钟 | 区分 1156 nm 与 578 nm 的用途，三路红外及 Rabi 探测光配光纤相噪消除。 | 哪些端口验相位，验收平面在传输光纤的哪一端？ |
| [Sam Hedges · 2023](https://etheses.bham.ac.uk/id/eprint/15167/7/Hedges2024PhD.pdf#page=84) · §3.3.3，PDF 84–87 | Sr 干涉仪 | 461 与 689 nm 先用二向色镜合束再分三轴、回射。推送光以装载量优化，直接穿过云心反而会吹走原子。 | 目标是几何重合，还是特定时序下的装载效果？ |
| [Benjamin C. Adams · 2023](https://etheses.bham.ac.uk/id/eprint/14910/1/Adams2024PhD.pdf#page=125) · §5.2、图 5.8，PDF 125–127 | Rb 原子重力仪 | 放大后的冷却光用半波片与 PBS 分三支。各支双程 AOM 提供约 25 MHz 调谐范围，频率改变时尽量少改出光功率。 | 扫频过程中还要守住哪些功率和指向条件？ |
| [Thomas Easton · 2023](https://etheses.bham.ac.uk/id/eprint/14821/1/Easton2024PhD.pdf#page=40) · 图 2.6，PDF 40–41 | 超冷气体势场平台 | 径向 MOT 光与竖直方向成 45°，给上、下方物镜留空间。两色偶极阱各用 AOM 执行实验中的功率变化。 | 哪些物镜、真空窗口和视场在排板前已经固定？ |
| [Emma G. Deist · 2022](https://static1.squarespace.com/static/56faeba459827e51fccdab15/t/641a62fd0c3fcc7d658aa0d5/1679450891677/thesis_Emma_Deist.pdf#page=32) · 图 3.2，PDF 32–33 | 腔与单原子光镊 | 冷却和再泵浦在 2×4 与 2×6 光纤分路器中合并并分配，成像使用另一组 2×2 接口。 | 光纤组件已经实现的分配和合束，还需要在自由空间重复一次吗？ |
| [Jan Trautmann · 2022](https://ultracold.sr/publications/thesis_jan_trautmann.pdf#page=93) · 图 5.9，PDF 93–94 | Sr 晶格偏振 | 研究要求在实验序列中改变晶格偏振，因此这里出现电动波片。强度反馈另作用在各路 AOM 上。 | 若偏振本身变成实验自变量，应该重新选择哪些执行器？ |
| [Andrew J. Pyle · 2019](https://saaubi.people.wm.edu/ResearchGroup/AubinTheses/Pyle_PhD_2019.pdf#page=89) · PDF 89 | MOT 对向光平衡 | 先分三轴，再各自分对向两束。作者记录同轴功率平衡按天调，几何对准约每年一两次。 | 经常需要调试，是否就意味着相邻两次实验要改变？ |
| [Chun-Chia Chen · 2019](https://strontiumbec.com/StrontiumLab/Theses/Chun-Chia_Chen_PhD_thesis.pdf#page=43) · 图 2.11、2.13，PDF 38–39、42–43 | 连续 Sr 平台 | 三路偶极阱分别服务于输运、储备与局部深阱。用半波片分功率。复泵光按真空区和用途分配。 | 同为三路，比例、总量和时序的实际目标相同吗？ |
| [Daniel Benedicto-Orenes · 2017](https://etheses.bham.ac.uk/id/eprint/8073/1/BenedictoOrenes18PhD.pdf#page=41) · 图 2.7、2.8，PDF 40–42 | Rb 自旋 1 凝聚体 | 冷却与复泵合束后再分三路，各接 1×2 保偏光纤分路器，得到六路 3D MOT 光。 | 六个方向是否强制要求六个独立的入纤头？ |
| [Graham Edge · 2017](https://www.physics.utoronto.ca/~jht/reprints/EdgePhDthesis.pdf#page=59) · PDF 59 | 费米气体显微镜 | 电动波片与 PBS 在实验循环中把功率分给偶极阱光或光晶格光。 | 两项功能错时使用时，能否共享同一功率资源？ |
| [Robert Heck · 2016](https://phys.au.dk/fileadmin/ingen_mappe_valgt/PhD_thesis_Robert.pdf#page=50) · 图 3.3，PDF 50–51 | Rb 光阱与晶格 | 电动半波片在两个腔的横向偶极阱路径间切换。光纤后的光电探测器向 AOM 稳功率回路提供信号。 | 光送到哪里和送达功率是否稳定，要由同一个执行器负责吗？ |

另有[王帅，清华大学，2024，《中性原子阵列平台的搭建》](https://newetds.lib.tsinghua.edu.cn/qh/paper/summary?dbCode=ETDQH&sysId=295611)。公开摘要区分冷却、控制、AOD 和 SLM 产生的光镊阵列，适合核对系统边界。未将仅凭公开摘要可知的内容作为详细器件配置的依据。

## 读图与落板之间

Guariento 的图 5.19 画了具体驱动标注，后页正文还讨论了器件中心频率与级次。例如减速支路图中标 −360 MHz，正文按 350 MHz 的器件和约 −230 MHz 的基准讨论。不能把两处数字拼成一个已标定工作点。实际要以同一参考、同一状态和有符号的级次重建频率表。

图能支持模块接口和控制归属的推断。镜面朝向、姿态、安装孔、净口径、最坏光功率与操作空间要回到实际器件核验。对应的[重放算例](operating-points.zh-CN.md)使用独立合成数值。
