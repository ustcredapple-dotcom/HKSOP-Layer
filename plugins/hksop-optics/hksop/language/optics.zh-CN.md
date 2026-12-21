# 从光束端口到可重放的光路

**HKSOP/0.7 · Layer 1.8.1 · bench@1**

光斑已对准耦合头中心，锁紧镜架后能保持在允差内吗？两片半波片共用一根调节轴，还能把一路光三等分吗？下面把这两个问题写进光路图，逐步核对计算结果。

## 1. 在哪个截面读光束

先给每个端口取名，指定参考面、传播方向、局部横竖轴和偏振基底。以输入端口 `I` 为例，下面的 17 项把安装几何和光学状态放在同一张教学表里。前 5 项描述名义光轴，后 12 项是 [bench@1 的光学字段](../library/models.py)。

| 序号 | 物理量 | 文件中的表示 | 单位 |
| --- | --- | --- | --- |
| 1 | 平台横坐标 $x$ | `point_mm[0]` | mm |
| 2 | 平台纵坐标 $y$ | `point_mm[1]` | mm |
| 3 | 光轴高度 $z$ | `point_mm[2]` | mm |
| 4 | 从 $+Z$ 量起的极角 $\theta$ | 由 `dir` 表示 | °（读图） |
| 5 | 从 $+X$ 向 $+Y$ 量起的方位角 $\varphi$ | 由 `dir` 表示 | °（读图） |
| 6 | 横向偏移 $\delta x$ | `dx` | µm |
| 7 | 横向角偏 $\delta\alpha$ | `da` | µrad |
| 8 | 竖向偏移 $\delta h$ | `dh` | µm |
| 9 | 竖向角偏 $\delta\beta$ | `db` | µrad |
| 10 | 总功率 $S_0$ | `power` | mW |
| 11 | P 与 S 的功率差 $S_1$ | `s1` | mW |
| 12 | $+45^\circ$ 与 $-45^\circ$ 线偏振功率差 $S_2$ | `s2` | mW |
| 13 | 圆偏振分量 $S_3=2\,\mathrm{Im}(E_p^* E_s)$ | `s3` | mW |
| 14 | 参考真空波长 | `lambda` | nm |
| 15 | 相对参考频率的累计频移 | `freqShift` | MHz |
| 16 | 高斯束参数 $q$ 的实部，束腰到参考面的有符号距离 | `qRe` | mm |
| 17 | $q$ 的虚部，瑞利长度 | `qIm` | mm |

**几何写在哪里？** [实物化请求](../standards/realization.md)的 `placement.ports.I` 存参考点和单位方向。例如 `{"point_mm":[50,75,62.5],"dir":[0,1,0]}` 表示沿 $+Y$ 传播。方向有两个自由度，文件用三个方向余弦表示。这里的方位角与 `polarization@2` 中的线偏振角 `phi` 含义不同。

**光学量写在哪里？** `document.vectors.I.v` 存当前用到的分量。`trace` 可只算 `{"dx":0,"da":0}` 这一对。`bench@1` 要求 `dx,da`、`dh,db`、`qRe,qIm` 各自成对。计算偏振时同时提供 `power,s1,s2,s3`，满足 $S_1^2+S_2^2+S_3^2\le S_0^2$。功率非负，波长和 `qIm` 为正。每次过镜后都沿新的名义光轴读偏差。

### 横向读一行

同一个量常有五类信息。下表以接收面上的横移为例，数值仅作示范。

| 信息 | 示例 | 在 1.8.1 中怎样表达 |
| --- | --- | --- |
| 设定值 | 名义横移 0 µm | 根输入给 `v`，输出由映射算得。目标中心写在约束的 `rhs` |
| 允许偏差 | 锁后 ±0.5 µm | `use` 取 `accept`，`cmp` 取 `==`，`tol` 取 `0.5` |
| 可调范围 | 希望能扫过 ±10 µm | 旋钮行程写入因子的 `range`。输出可调范围要从整条映射推导 |
| 精度 | 设定误差上界 0.1 µm | 记录标定依据和适用条件。若有可信的有界误差模型，可将相应误差源接入图 |
| 不确定度 | 标准不确定度 0.03 µm | 另附测量方法和相关性。标准不确定度不能直接当作最坏误差界 |

精度和不确定度没有统一的独立光束字段。`vectors` 里的 `note` 或 `source` 可指向依据，单独写备注不会改变计算。

## 2. 用端口名连接映射

请求中的 `document.format` 为 `HKSOP/0.7`，`document.root` 指向顶层映射。`mode` 分别用 `intent`、`candidate`、`record` 表达需求、候选和记录。[语法检查](core.py)要求矢量、映射和因子 ID 在同一命名空间内唯一。

- **接线。** `maps` 中的映射按 `in`、`out` 的顺序读写 `vectors` 中的矢量。上游输出与下游输入共用同一个矢量 ID。根输入的 `v` 给初值，给中间或输出矢量写 `v` 会增加等值验收断言。只想读取预测时把它留作 `{}`。
- **计算。** `group` 用 `children` 封装无环子图。叶子可调用 `bench_mirror` 等注册操作，也可用 `expr` 写输出表达式。`bench@1` 的 `params.fields` 要列出全部输入分量，没有变化的分量也要传递。`bench_pbs` 的两个出口依次为透射、反射。`ray1@2` 的 `split` 只分几何坐标。即使标记 `"shared":true`，也不能让两个光学器件各取一份完整的入射功率。
- **身份。** `hardware` 标识实物，`@ID` 引用一个物理因子。双程通过同一器件要写两个映射，引用同一组旋钮。同型号的两片波片可以有不同因子。[替换子图](../design/document.py)时按有序边界对接，私有 ID 按实例重命名，共用的因子显式绑定。

`factors` 中的每个因子用 `unit` 和 `value` 给出单位与当前值。`fixed` 是常量，`design` 和 `install` 分别表示设计及安装时确定的量，`control` 是可调设定，`noise` 是锁紧后仍会变化的量，`goal` 是外部请求值。连续行程用闭区间 `range`，离散档位用 `choices`。同一个 `@ID` 在同一工况下只能取同一个值。

[编译器](compiler.py)从模型引入字段单位。自定义字段在 `document.units` 中声明，例如 `{"dx":"um","da":"urad"}`。文件中 µm、µrad 写作 `um`、`urad`。波片快轴角用 `deg`，`expr` 的三角函数用 `rad`。换单位要写清倍率，例如 `["scale",0.001,"um","mm","I.dx"]`。精确分数可以写成 `{"$q":[1,3]}`。周期角做等值比较时读最短有符号差，旋钮行程仍按实际机械坐标检查。

### 工程约束问的是什么

`constraints` 中的比较用 `lhs` 减 `rhs` 得到残差，`cmp` 支持 `==`、`<=`、`>=`。绝对容差 `tol` 默认是零。

| `use` | 要回答的问题 |
| --- | --- |
| `domain` | 哪些联合取值在物理上允许？ |
| `window` | 已知哪些观测或定位条件？由此缩小预测范围时，结论以这些条件为前提 |
| `target` | 在名义工况下，能否找到一组旋钮值同时满足所有目标？ |
| `accept` | 锁定当前旋钮后，所有允许的扰动都能通过吗？ |

`target` 与 `accept` 不裁剪预测范围。`diagnose` 的 `targets` 参数只选要查看的分量。找到名义解 `witness` 后，仍需在该设定下检查锁后验收。

## 3. 镜面反射和自由传播

从仓库根目录用 Python 3.11 或更新版本运行。以下命令共用同一个终端，无需 CAD 库。

```sh
export PYTHONPATH="$PWD/plugins/hksop-optics"
python3 -m hksop --version
drift=plugins/hksop-optics/hksop/examples/drift.json
python3 -m hksop validate "$drift"
python3 -m hksop trace "$drift"
python3 -m hksop diagnose --example drift
```

[drift.json](../examples/drift.json) 的顶层映射 `arm` 把 `I` 接到 `head`。内部由 `M1` 反射到 `reflected`，再由 `D` 传播到 `head`。只跟踪横向偏移 $x$（µm）和小角偏差 $\alpha$（µrad）。在本例的局部正号约定下，镜面机械微转 $u$ 和锁后漂移 $e$ 都使出射角改变两倍。传播距离 $L$ 用 mm。

$$
\begin{aligned}
x_M &= x_I, & \alpha_M &= \alpha_I+2(u+e), \\
x_{\mathrm{head}} &= x_M+\frac{L}{1000}\alpha_M, &
\alpha_{\mathrm{head}} &= \alpha_M .
\end{aligned}
$$

这里 1 mm × 1 µrad = 0.001 µm。`M1` 的 `params.turn` 为 `["@drift"]`，只接入 `noise` 因子，故 $u=0$。取 $x_I=\alpha_I=0$、$L=230$，得到 $x_{\mathrm{head}}=0.46e$。

| 看哪里 | 读到的结果 |
| --- | --- |
| `validate` 的 `order` | `["M1","D"]`，语法与接线通过 |
| `trace` 的 `outputs.head.dx` | 当前 $e=0$，横移为零。`comparisons[0].satisfied` 为 `true` |
| `diagnose` 的 `fields["head.dx"].locked` | $e\in[-5,5]$，横移遍及 $[-2.3,2.3]$ µm。分数 `{"$q":[23,10]}` 即 2.3 |
| `accept[0].state` 与 `robust.counterexample` | 验收为 `fail`。取 $e=-5$ µrad，横移为 $-2.3$ µm，超出 ±0.5 µm |

反过来，如果只有这一项漂移，允许的机械漂移上界是 $0.5/0.46=25/23$ µrad，约 1.087 µrad。本例的 `aperture_state` 仍是 `unknown`，还缺通光口径等数据。

## 4. 399 nm 一分三，两个旋钮能否共轴

设输入为 90 mW 的纯 P 光，每级含一片理想半波片和一个偏振分光棱镜（PBS）。首级反射口为 A，透射余光进入第二级。次级反射口为 B，透射口为 C。各级都以纯 P 入射，局部基底衔接一致，忽略损耗。

入射功率为 $P$ 时，半波片快轴角 $\theta$ 使 $S_1'=P\cos(4\theta)$。`bench_pbs` 按 `[T, R]` 顺序给出两个功率 $(P+S_1')/2$ 和 $(P-S_1')/2$。令反射份额 $r_i=\sin^2(2\theta_i)$，则

$$
(A,B,C)=90\bigl(r_1,\ (1-r_1)r_2,\ (1-r_1)(1-r_2)\bigr)\ \mathrm{mW}.
$$

要求三路各 30 mW，先令 $r_1=30/90$，再令 $r_2=30/60$。在 $0^\circ$ 到 $45^\circ$ 内用 $\theta_i=\frac{1}{2}\arcsin\sqrt{r_i}$ 反求，得 **17.63219484° 和 22.5°**。若首级取走全部入射功率，余光为零，独立的第二个角可任取。

**共轴反例。** 设两片快轴同零点、同方向、同转角，两个映射引用同一因子。此时 $r_1=r_2=r$，所以 $B=90r(1-r)\le 22.5$ mW。即使给每路 ±0.01 mW 允差，B 也达不到要求。这个上界覆盖整段行程，单独试一个角度无法证明无解。

### 用同一张图重放

内置 [fiber.json](../examples/fiber.json) 用 100 mW 输入、每路至少 20 mW、三路独立调功。直接运行 `python3 -m hksop propose --example fiber` 会得到各约 26.67 mW，合计约 20 mW 进弃光口。下面只在内存里改成 90 mW 三等分。关掉 `independent_power` 要求，允许两级分光承担分配任务。第二次追迹再让两片波片共用第一根轴。

```sh
python3 - <<'PY'
import json
import subprocess
import sys
from pathlib import Path

def cli(action, request):
    cmd = [sys.executable, "-m", "hksop", action]
    return json.loads(subprocess.check_output(cmd, input=json.dumps(request).encode()))

source = Path("plugins/hksop-optics/hksop/examples/fiber.json")
request = json.loads(source.read_text(encoding="utf-8"))
request["document"]["vectors"]["I"]["v"]["power"] = 90
request["requirements"]["independent_power"] = False
for rule in request["document"]["constraints"]:
    rule.update(cmp="==", rhs=30, tol=0.01)

proposal = cli("propose", request)
print(proposal["nominal"], proposal["state"], proposal["angles_deg"])
doc = proposal["design"]["document"]
print(cli("solve", {"document": doc})["reason"])

for shared in (False, True):
    if shared:
        doc["maps"]["F__H2"]["params"]["axis"] = "@F__axisH1"
        del doc["factors"]["F__axisH2"]
    result = cli("trace", {"document": doc})
    powers = [round(result["outputs"][p]["power"], 5) for p in ("A", "B", "C")]
    print(shared, powers, [c["satisfied"] for c in result["comparisons"]])
PY
```

| 设置 | A、B、C 功率（mW） | 三项目标 |
| --- | --- | --- |
| `False` · 两个独立角 | 30、30、30 | 全部通过 |
| `True` · 共用第一个角 | 30、20、40 | 仅 A 通过 |

[专用分光设计器](../design/synthesis.py)给出 `nominal: pass`，整体 `state: unknown`。它找到了名义解，仍需验证口径、耦合效率和装调条件。通用 `solve` 返回 `No affine reduction for cos`，表明当前仿射算法无法消去这里的余弦项。共轴无解的依据是上面的解析上界。

## 5. 从单个目标到整段覆盖

令 $C(g,u,e)$ 表示目标 $g$ 在设定 $u$、扰动 $e$ 下合格。单个锁后目标要求 $\exists u\,\forall e\; C(g,u,e)$。固定设计与安装后，若每次知道新目标再重新调节，整段覆盖要求 $\forall g\in T\,\exists u\,\forall e\; C(g,u,e)$。每个分量分别可达，不能保证任意组合都可达。

```sh
python3 -m hksop search --example steering
python3 -m hksop tune --example double_pass
```

- [差动转向](../examples/steering.json)给出有限组替换规则。`search` 找到控制量 `System__Pair__drive = 4` µrad，使两路名义角偏同时达到 $+8$ 和 $-8$ µrad。结论限于提供的规则和约束。
- [双程 AOM](../examples/double_pass.json)使用合成标定。`tune` 对 `HKSOP-Tuning/1` 的 `ranges` 检查联合覆盖，对 `hold` 检查整个控制区间，对 `stages` 分阶段重放。功率单独可达 0–81 mW，频移从 150 到 170 MHz 时，`joint.common_range` 为 0–49 mW，`exact` 为 `true`。零功率时频移不可观测。示例要求 10–40 mW，联合覆盖通过。若把上限改成 60 mW，170 MHz 与 60 mW 就构成一个反例。这里验证的是静态射频响应，其余因子固定在工作值。

**执行边界。** [仿射求解器](../engine/solver.py)处理已赋值的常量、有界连续控制与扰动，支持周期等式。`diagnose` 对非线性图可给工作点和局部灵敏度，局部秩不能证明区间覆盖。`contract` 可声明目标和可见观测，1.8.1 的 `solve` 和 `tune` 都无法求一般观测策略。证据不足时保留 `unknown`，只在已证明超限或不可行的范围内报告 `fail`。

复核时保留版本、原请求、使用的模型与标定、旋钮值和扰动范围。从 `trace` 输出的 `vectors` 找到变化的中间截面，再看 `outputs`、`comparisons` 和 `aperture_state`。需要归档时，可给上述 `diagnose` 命令追加 `--bundle` 和一个尚不存在的目录名，再用 `python3 -m hksop verify` 加该目录名重算。[重放一致](../delivery.py)只说明记录的计算可复现。`manufacturing_released` 仍为 `false`。实际装配、锁后实测与制造放行需要各自的证据。

相关测试见[端口与共享因子](../../../../tests/test_workflow.py)、[物理状态检查](../../../../tests/test_optics.py)和[联合覆盖反例](../../../../tests/test_tuning.py)。
