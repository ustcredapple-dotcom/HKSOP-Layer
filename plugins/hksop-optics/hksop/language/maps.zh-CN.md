# 光学映射词典

HKSOP/0.7 · Layer 1.8.1 · [4 个模型，20 个注册操作](../library/models.py#L508-L538)

在请求的 `models` 里选模型，在 `document.maps` 的每个节点用 `op` 选操作。省略 `models` 时，[默认加载](../tools.py#L269-L272) `bench@1`。以下均为单输入，除分支和套件外均为单输出。完整光路示例见[端口、接线与重放](optics.zh-CN.md)。

| 模型 | 操作数 | 输入与输出 |
| --- | ---: | --- |
| [`ray1@2`](../library/models.py#L442-L478) | 5 | 单平面光线偏差 `dx,da` |
| [`polarization@2`](../library/models.py#L481-L488) | 1 | 线偏振方位角 `phi` |
| [`gaussian@1`](../library/models.py#L491-L505) | 1 | 复光束参数 `qRe,qIm` |
| [`bench@1`](../library/models.py#L17-L75) | 13 | `params.fields` 声明本次传递的光束分量 |

## 读公式的约定

- 在各段名义光轴的展开坐标系中，$(x,a)$ 表示横向 `dx,da` 或竖向 `dh,db`，单位为 µm、µrad，文件写 `um`、`urad`。$q=\mathrm{qRe}+i\,\mathrm{qIm}$ 用 mm。`lambda` 是参考波长（nm），$\nu$ 是 `freqShift`（MHz）。
- `bench@1` 的[字段与状态检查](../library/models.py#L84-L122)要求上述三对字段各自成对。可以只传功率 $P$，涉及偏振就传齐 $S=(P,A,B,C)$，依次对应 `power,s1,s2,s3`，均为 mW。要求 $P\ge0$、$A^2+B^2+C^2\le P^2$，波长及 $q$ 的虚部为正。
- [编译器](compiler.py#L142-L169)检查每个出口有没有漏掉输入字段。`bench@1` 先复制所列字段，再应用下述变化。多个模型用 `+` 同时写入不同字段，例如 `space+q_space` 共用 `length`。串联应写两个节点。`group` 和 `expr` 属于语言结构。
- [参数引用](../library/models.py#L125-L159)中的 `@ID` 指向同一个全局因子，重复经过同一旋钮要复用该 ID。`hardware` 标识实物。允许引用的标量要匹配单位，[整个因子域](../engine/pipeline.py#L121-L149)也要满足相应数值限制。
- 下文 $\eta$ 表示无量纲 `eta`，$\rho$ 表示 `reflectance`，取值均在 $[0,1]$。`bench@1` 的[最后一步](../library/models.py#L387-L435)将功率和存在的三个偏振分量一起乘以相应效率，其他字段不乘。显式写 `eta` 需要 `power`，可选时默认 1。RF 标定与部分套件有专门规则。

## 近轴光线与高斯束

[横、竖两轴的计算与复参数变换](../library/models.py#L348-L384)中，传播距离和焦距都用 mm。式中的 1000 来自 µm、µrad 与 mm 的换算。下表按所传字段计算，`ray1@2` 只处理横向光线，`gaussian@1` 只处理 $q$。

| 操作 | 输入 → 输出 | 参数和限制 |
| --- | --- | --- |
| `space`、`bench_space`、`q_space` | $(x,a)\mapsto(x+La/1000,a)$，$q\mapsto q+L$ | `length` 为 $L\ge0$ mm。`space`、`q_space` 要求常数，`bench_space` 也接受因子。 |
| `lens`、`bench_lens` | $(x,a)\mapsto(x,a-1000x/f)$，$q\mapsto q/(1-q/f)$ | 薄透镜 `focal` 为 $f\ne0$ mm。`lens` 要求常数。`bench_lens` 至少有一组光线或 $q$，连续焦距区间不得跨零。 |
| `mirror`、`bench_mirror` | $(x,a)\mapsto(\sigma x,\sigma a+2\sum_j g_j u_j)$ | 横向用 `sign,turn`，竖向用 `sign_y,tilt`。符号 $\sigma=\pm1$，默认 $+1$。机械角 $u_j$ 用 µrad，增益 $g_j$ 默认 1。符号只作用于入射偏差。 |
| `split` | 第 $j$ 口为 $(\sigma_j x,\sigma_j a)$ | 至少两口，`signs` 按出口顺序逐一给出 $\pm1$，只分配几何坐标。 |
| `identity` | $(x,a)\mapsto(x,a)$ | 省略 `params`，传空对象也会报错。 |

`mirror` 必须给 `turn` 列表，角度用 `@ID` 引用。`bench_mirror` 的两轴列表均可省，也能放常数。列表项可写 `{"factor":"@tip","gain":-1}`，增益为有理常数。同一轴不能重复计入同一个 ID。镜面名义折转由局部基底描述，式中的两倍角只对应微调。

## 波片与偏振分光

[快轴与相位公式](../library/models.py#L304-L345)中角度参数用 `deg`。记 $c_j=\cos(j\theta)$、$s_j=\sin(j\theta)$，三角函数按度求值。采用 $C=2\,\mathrm{Im}(E_p^*E_s)$，四分之一波片的慢轴相位延迟为 $+\pi/2$。

| 操作 | 输入 → 输出 | 参数和限制 |
| --- | --- | --- |
| `hwp` | $\phi'=2\theta-\phi$ | `polarization@2` 的 `axis` 和 `phi` 均用度。传播保留展开角，直接比较默认按 [180° 周期](core.py#L162-L185)。要比较展开值写 `"period":null`。 |
| `bench_hwp` | $(A,B,C)\mapsto(c_4 A+s_4 B,\ s_4 A-c_4 B,\ -C)$ | `axis` 为快轴角 $\theta$，效率缩放前 $P$ 保持不变。 |
| `bench_qwp` | 令 $D=c_2 A+s_2 B$，输出 $(c_2D+s_2C,\ s_2D-c_2C,\ c_2B-s_2A)$ | `axis` 为快轴角。例如纯 P 光经 $45^\circ$ 快轴后得到 $C'=-P$，此处取 $\eta=1$。 |
| `bench_dual` | 对同一 $S$ 先后应用上两式 | `hwp`、`qwp` 分别给两个快轴角。`order` 默认 `QWP_HWP`，也可选 `HWP_QWP`。效率在两片之后乘一次。 |

[分光和单口传输](../library/models.py#L417-L434)使用局部 P/S 基底。双出口固定为 **先透射 T，后反射 R**。每个携带功率的输入口只能由一个 [`bench@1` 节点消费](../engine/pipeline.py#L41-L61)。

| 操作 | 输入 → 输出 | 参数和限制 |
| --- | --- | --- |
| `bench_pbs` | $T=\eta(P+A)/2$，$R=\eta(P-A)/2$。两口分别为 $(T,T,0,0)$、$(R,-R,0,0)$ | 需要完整 $S$。理想正交投影，未引入漏偏振或消光比。 |
| `bench_sampler` | $S_T=\eta(1-\rho)S$，$S_R=\eta\rho S$ | 必须给功率和 `reflectance`。只传功率时同式用 $P$，不分辨偏振。 |
| `bench_isolator` | 无 `axis` 时为 $\eta S$。有轴时令 $p=\eta(P+c_2 A+s_2 B)/2$，输出 $(p,c_2p,s_2p,0)$ | 必须给 `eta`。有轴时需要完整 $S$，只模拟正向检偏和衰减，未计算反向隔离。 |
| `bench_coupler` | $P'=\eta P$，有偏振时 $S'=\eta S$。光线、$q$、波长、频移原样传递 | 必须给 `eta`。程序不从入射偏移、倾角或模场重叠推算耦合效率。 |

## 声光调制

两个操作都只跟踪一个衍射级次 $m$，用 `order` 指定。射频 $F$ 用 MHz，累计频移为 $\nu'=\nu+mF$。参考波长 `lambda` 保持原值。

| 操作 | 输入 → 输出 | 参数和限制 |
| --- | --- | --- |
| [`bench_aom`](../library/models.py#L279-L288) | 更新频移。跟踪功率时按所选级次的 $\eta$ 缩放。角偏不变。 | `rf` 非负，$m\in\{-1,0,1\}$。要求 `freqShift`，若传 `power` 必须给 `eta`。 |
| [`bench_aom_rf`](../library/aom.py#L79-L112) | 更新频移、两轴角偏，以标定表插值效率缩放功率与偏振。 | $m=\pm1$。至少传 `lambda,power,freqShift,dx,da,dh,db` 七个字段。必须指定 `device`，不能另给 `params.eta`。 |

**标定表怎么读。** `rf` 与 `drive` 分别引用不同的 `fixed` 或 `control` 因子，单位为 MHz 和 W。[`calibration`](../library/aom.py#L38-L76) 记录 `source`、`wavelength_nm`、递增的两点坐标 `rf_mhz` 与 `drive_w`、`eta`、`reference_mhz` 和 `slope_urad_per_mhz`。频率为正，驱动功率非负，参考频率在表内。即使只算工作点，整个允许域也要落入同一标定矩形。

令 $x=(F-F_0)/(F_1-F_0)$、$y=(W-W_0)/(W_1-W_0)$ 为射频和驱动功率的归一化坐标。效率表按**频率排成行、功率排成列**。每格 $e_{ij}\in[0,1]$。若两轴斜率为 $(k_a,k_b)$，单位 µrad/MHz，则

$$
\begin{aligned}
\eta&=(1-x)[(1-y)e_{00}+ye_{01}]+x[(1-y)e_{10}+ye_{11}],\\
(a',b')&=(a,b)+m(F-F_{\mathrm{ref}})(k_a,k_b).
\end{aligned}
$$

这里 $a,b$ 分别为 `da,db`。同一 [`device` 的多次访问](../engine/pipeline.py#L64-L108)必须共用同一对射频和功率因子。若指定 `hardware`，其 ID 与 `device` 一一对应。入射波长要能追溯到与标定值相等的常数或固定因子。缺标定或超出覆盖域时保留 `unknown`。

用[双程示例](../examples/double_pass.json)中的合成表，把射频调到 82 MHz，驱动保持 0.5 W。单次 $+1$ 级衍射得到 $\eta=0.38$，两轴分别增加 300、400 µrad。双程要把返回光路接回第二次访问，逐次更新状态。

## 标准套件

[`bench_kit`](../library/models.py#L215-L266) 按 `kit` 查[固定姿态](../library/kits.py#L31-L85)，要求 `dx,da,dh,db`。可传 `step_sha256` 核对版本。出口按 `directions` 排列，终端无出口，单口可能是 T 或 R。各出口在自身展开坐标系中继承偏差，不再施加一次安装转角。

| 条件 | 实际变化与限制 |
| --- | --- |
| 双口分光、衰减、旁路 | 双口且跟踪功率时必须给 `reflectance`，采用 `bench_sampler` 的分配式。其余情况不可给该参数。ND 跟踪功率时要求 `eta`，终端和无光学表面的旁路禁止给 `eta`。 |
| LL-UMA1、XYC1 | 仅 LL-UMA1 的 R 口可用 `trim_urad`，给 `da` 增加两倍微转。XYC1 的 `center_um` 移动孔径中心，不改变光线坐标。 |
| WPC2、PEM | 跟踪偏振时，WPC2 要显式给 `hwp,qwp,order`。PEM 需 `axis` 和瞬时 `retardance_deg`，不自行生成时间波形。 |
| OBJ-P3 | 给定 `focal` 时应用薄透镜公式，传播 $q$ 时必须给焦距。 |

[PEM 的瞬时变换](../library/models.py#L327-L337)沿用波片的 $D$。令 $E=c_2B-s_2A$、$\delta$ 为延迟角，$E'=E\cos\delta-C\sin\delta$，则输出为 $(c_2D-s_2E',s_2D+c_2E',E\sin\delta+C\cos\delta)$，再做效率缩放。

**分开读传播和通光结果。** [套件口径约束](../library/kits.py#L224-L263)可限制输入域。[入口检查](../engine/entrance.py#L124-L142)对 `bench_space` 以外的 `bench@1` 映射另查光斑、偏心、入射角与净孔径。`aperture_state` 缺证据时为 `unknown`。[损耗上界](../library/aperture.py#L62-L84)用于判定通光条件，不会自动从输出功率中扣除。
