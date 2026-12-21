# HKsop 递归结构证明导读

[`HKsop.lean`](./HKsop.lean) 用 Lean 4.8.0 自带的 `Init` 定义有类型的接线和验收。**把多层设计器编成一张图后，怎样判断给定方案在每种工况下都有结果，且每条运行都满足目标？** 主定理把这个问题分成覆盖与安全性两项。

## 从两束光看两项义务

[双光束模型](./HKsop.lean#L693-L712) 用两个布尔值表示两束光的偏差符号，目标是两者相同。`shared` 允许同号的两种组合，`separate` 允许全部四种。单看任一束，两种方案都能给出正负两种符号。

| 设计器 | 可能交出的方案 | 每个请求及下层输入都有结果 | 所有结果都同号 |
| --- | --- | --- | --- |
| `careful` | `shared` | 是 | 是 |
| `mixed` | `shared`、`separate` | 是 | 否，可能出现 `(false, true)` |

**覆盖**要求每个声明的输入都有结果。对设计器，还要求每个局部请求都有候选，且它可能交出的**每个**候选都递归满足覆盖。**安全性**要求每个可达结果都符合目标。`mixed` 说明覆盖不能推出安全性。反过来，某个输入若没有结果，单独的全称蕴含仍可成立。第 40 条说明隐藏候选后为何容易漏掉这种缺口。

## 主定理怎样拼起来

固定模型 `m`、有限层结构 `t`、请求 `q` 和候选 `k`。第 29 条 [主定理](./HKsop.lean#L510-L513) 给出以下等价式，名字在 `HKsop` 内解析。

```lean
meaning m (Stack.buildChecked t) q k ↔
  Stack.coverage m t k ∧
  (∀ z, Run m t.openAll.flow k z → meaning m t.openAll.goal q z)
```

1. **把两项义务编入图。** 第 27 条用 `strictSynth` 检查每个输入是否能得到输出，再检验所有输出。第 28 条按 `t` 归纳，得到左侧等价于逐层定义的 `Stack.verified m t q k`。
2. **把覆盖单独保留。** 第 22 条将 `verified` 分成 `coverage` 与 `build` 的安全性。第 16、24、25 条说明逐层验收和展开后的一次验收对安全性给出同样的判断。
3. **把可达性换成运行记录。** 第 17 条把“结果可达”与“存在运行记录”互换。第 26 条据此得到右侧。第 29 条直接串联第 28、26 条。

[模型的责任](./HKsop.lean#L15-L19) 是给出承诺的输入类型，并显式保留可达的失败。即使某输入已有成功结果，模型若删掉同一输入的失败分支，覆盖检查也无法恢复它。**证明针对给定关系的语义。** 它没有证明器件物理模型正确、实际方案存在，或搜索会终止。

## 44 条定理逐项阅读

编号与[文件末尾的公理依赖检查](./HKsop.lean#L753-L797)一致。链接指向声明和证明。`Same` 指逐点逻辑等价，`Sub` 指逐点蕴含。下表默认接口类型匹配，涉及图时固定基础库 `P` 和解释 `m : Model P`。额外假设在各行列明。

### 1. 对给定方案做全称验收

[关系定义](./HKsop.lean#L25-L31) 中，`B k z` 表示方案 `k` 可产生结果 `z`，`G q z` 表示请求 `q` 接受它。`safe B G q k` 要求 `∀ z, B k z → G q z`。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 1 | [`HKsop.adjunction`](./HKsop.lean#L36-L43) | 对任意选择关系 `R`，先选方案再运行所得的结果都满足 `G`，当且仅当 `R` 只选 `safe B G` 中的方案。 |
| 2 | [`HKsop.greatest`](./HKsop.lean#L45-L47) | `safe B G` 自身满足结果包含条件，并包含所有满足该条件的选择关系。 |
| 3 | [`HKsop.unique`](./HKsop.lean#L49-L54) | 若用 `D` 替换第 1 条的 `safe B G` 后等价式对每个 `R` 仍成立，则两者逐点等价。 |
| 4 | [`HKsop.staged`](./HKsop.lean#L56-L64) | 对串联 `seq F B`，从终点反推等价于先沿 `B` 反推，再沿 `F` 反推。 |
| 5 | [`HKsop.per_case`](./HKsop.lean#L71-L74) | 已知候选携带 [`Covered` 证明](./HKsop.lean#L66-L69)，且通过 `safe (eligible B) G`，则每个输入至少有一个输出，全部输出都合格。 |

### 2. 用同一套接线表达组合

[`Net` 与 `meaning`](./HKsop.lean#L78-L118) 把图解释成关系。`splice` 的两个子图共用同一个内部赋值。`inspect` 接受已给定的低一秩候选族，候选目录可以无限。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 6 | [`HKsop.chain_meaning`](./HKsop.lean#L120-L122) | 串联图成立当且仅当存在某个中间值，能同时接通前后两段。 |
| 7 | [`HKsop.parallel_meaning`](./HKsop.lean#L124-L130) | 给定成对输入和输出，并联图成立当且仅当两个分量各自成立。 |
| 8 | [`HKsop.shift_meaning`](./HKsop.lean#L132-L137) | `shift` 把 `(x,y) → z` 改写为 `x → (y,z)`，保留同一个 `y`。 |
| 9 | [`HKsop.inspect_beta`](./HKsop.lean#L139-L141) | 用 `inspect d` 检查 `k` 和 `(x,y)`，等价于直接检查 `d k` 的输入输出。 |
| 10 | [`HKsop.chain_assoc`](./HKsop.lean#L143-L151) | 三段串联改变括号，端口关系保持逐点等价。 |
| 11 | [`HKsop.wire_unit`](./HKsop.lean#L153-L170) | 在图的输入或输出侧串接恒等线，端口关系都不变。 |

### 3. 从一个方案到多层设计器

[`Plan`、`synth` 与 `tower`](./HKsop.lean#L174-L201) 区分方案、依赖方案的策略以及生成候选的设计器。可观察信息与因果限制由策略类型给定。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 12 | [`HKsop.same_observation`](./HKsop.lean#L182-L184) | 固定动作函数 `act`。若两种环境的观测相同，应用该函数得到的动作也相同。 |
| 13 | [`HKsop.synth_spec`](./HKsop.lean#L190-L196) | 单层 `synth` 接受 `k`，当且仅当 `d k` 允许的每个输入输出对都符合 `g`。这里未要求覆盖。 |
| 14 | [`HKsop.tower_spec`](./HKsop.lean#L203-L215) | 设计器 `l` 满足上层要求 `a`，当且仅当对每个局部请求 `q`，它生成的每个 `k` 的全部运行都符合 `(a,q)` 对应的目标。 |
| 15 | [`HKsop.tower_flat`](./HKsop.lean#L218-L232) | 两层逐级验收，等价于串接生成器与候选执行图后验收一次。局部请求标签仍参与目标判断。 |
| 16 | [`HKsop.Stack.all_depth`](./HKsop.lean#L258-L269) | 对任意有限 [`Stack`](./HKsop.lean#L236-L256)，编译图 `build` 与直接递归写出的安全条件 `passes` 逐点等价。 |

### 4. 端口关系保留了什么

[`Run`](./HKsop.lean#L273-L286) 是运行记录的类型。接线保存内部赋值和子记录，`test` 保存全称验收的证明。第 20、21 条只涉及[两种指定的记录布局](./HKsop.lean#L324-L336)。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 17 | [`HKsop.support`](./HKsop.lean#L288-L315) | 任意图、任意端口值，`Run` 非空当且仅当 `meaning` 成立。这里不要求记录唯一。 |
| 18 | [`HKsop.chain_record`](./HKsop.lean#L317-L318) | 串联记录由中间值 `y` 及两段使用同一 `y` 的运行记录组成。 |
| 19 | [`HKsop.inspect_record`](./HKsop.lean#L320-L322) | `inspect d` 在指定 `k` 上的记录类型就是 `d k` 对应的记录类型。 |
| 20 | [`HKsop.repack_unpack`](./HKsop.lean#L338) | 对 `Packed` 记录，先展开再封装，原有共享赋值、各实例私有赋值和见证全部还原。 |
| 21 | [`HKsop.unpack_repack`](./HKsop.lean#L339) | 对 `Flat` 记录，先封装再展开也得到原记录。 |

### 5. 把覆盖和安全性合起来

[`coverage` 与 `verified`](./HKsop.lean#L343-L360) 先逐层检查每个可达候选。[`openAll`](./HKsop.lean#L392-L411) 则生成两张图，`flow` 收集执行结果和请求标签，`goal` 判断带标签的结果。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 22 | [`HKsop.Stack.covered_all_depth`](./HKsop.lean#L362-L388) | 任意有限层的 `verified` 恰好是 `coverage` 与 `build` 安全性的合取。 |
| 23 | [`HKsop.Stack.step_record`](./HKsop.lean#L413-L416) | 展开一层后的运行记录保留下层候选 `k`、生成它的记录，以及由同一 `k` 执行下层图的记录。 |
| 24 | [`HKsop.Stack.open_all_spec`](./HKsop.lean#L421-L435) | `once` 一次比较 `flow` 与 `goal`，所得关系和逐层 `passes` 等价。 |
| 25 | [`HKsop.Stack.once_eq`](./HKsop.lean#L437-L439) | 由第 16、24 条，`build` 与 `once` 逐点等价。该等价只涉及安全性。 |
| 26 | [`HKsop.Stack.verified_runs`](./HKsop.lean#L441-L453) | `verified` 成立当且仅当递归覆盖成立，且展开的目标接受每一条运行记录对应的结果 `z`。 |
| 27 | [`HKsop.strictSynth_spec`](./HKsop.lean#L471-L484) | [`strictSynth`](./HKsop.lean#L457-L469) 把候选的可运行输入域与全部输入比较，再做全称验收。两项合起来逐输入保证有结果且全部合格。 |
| 28 | [`HKsop.Stack.buildChecked_spec`](./HKsop.lean#L492-L507) | [`buildChecked`](./HKsop.lean#L488-L490) 在每层使用 `strictSynth`。对任意有限层结构，其图语义与递归的 `verified` 逐点等价。 |
| 29 | [`HKsop.Stack.recursive_closure`](./HKsop.lean#L510-L513) | 固定 `m,t,q,k`，编译后的严格验收当且仅当每层覆盖且每条端到端运行都满足目标。覆盖是等价式右侧必须证明的一项。 |

### 6. 有限结构与任意有限深度

[`Code`](./HKsop.lean#L518-L528) 由合法原件 `Leaf` 和有类型的二元连接规则 `Link` 生成。每棵树有限，整个目录无需有统一的大小上界。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 30 | [`HKsop.least`](./HKsop.lean#L531-L537) | 若性质 `C` 对每个原件成立，且在每条合法连接规则下保持，则它对全部生成树成立。 |
| 31 | [`HKsop.fold_unique`](./HKsop.lean#L547-L557) | 固定原件解释和连接解释。任何满足 [`fold` 两条递归方程](./HKsop.lean#L539-L545) 的 `read`，在每棵树上的值都等于 `fold`。 |
| 32 | [`HKsop.all_finite_designs`](./HKsop.lean#L560-L569) | 给定把原件和连接解释成同秩 `Net` 的 `prim`、`plug`，第 27 条适用于该规则库生成的每个有限候选。 |
| 33 | [`HKsop.Stack.arbitrary_depth`](./HKsop.lean#L585-L594) | 对每个自然数 `n` 和请求类型 `Q`，[`sample`](./HKsop.lean#L573-L583) 给出一个深度为 `n+1`、对所有请求都通过 `verified` 的例子。各层的候选类型都是 `Unit`。 |

### 7. 哪些推论需要额外条件

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 34 | [`HKsop.same_plan`](./HKsop.lean#L601-L606) | 固定同一请求和同一候选，保证联合目标等价于分别保证两个目标。分别找到不同候选不足以应用此式。 |
| 35 | [`HKsop.safe_not_monotone`](./HKsop.lean#L609-L615) | 固定目标，给行为关系增加坏结果可使原先安全的方案失效。布尔反例否定了对行为关系的单调递增性。 |
| 36 | [`HKsop.no_universal_decoder`](./HKsop.lean#L618-L623) | 对任意类型 `U` 和 `read : U → U → Prop`，对角谓词 `fun v => ¬ read v v` 无法由任何 `u : U` 表示。 |
| 37 | [`HKsop.positive_mono`](./HKsop.lean#L635-L649) | 若每个原子的关系都从 `m` 扩大到 `m'`，则满足 [`Positive`](./HKsop.lean#L627-L633) 的图也只会扩大关系。此条件递归排除 `test`。 |
| 38 | [`HKsop.no_positive_safe`](./HKsop.lean#L651-L660) | 若固定目标时各原子随行为 `B` 单调扩大，就不可能为每个布尔目标 `G` 选取某个秩上满足 `Positive` 的一张图，使它对所有 `B` 表达 `safe B G`。 |
| 39 | [`HKsop.same_not_records`](./HKsop.lean#L663-L677) | 两图端口关系可以相同，一图却额外记录一个布尔值。把它的记录经另一图往返，无法保证逐条还原。 |
| 40 | [`HKsop.lost_branch`](./HKsop.lean#L681-L691) | 两个候选中只有一个有运行。消去候选后每个输入都能得到合格输出，仍无法推出每个可选候选都有运行。 |

### 8. 回到双光束例子

以下四条都固定使用 [`HKsop.Example.model` 与 `task`](./HKsop.lean#L695-L712)。

| 序号 | 定理 | 假设与结论 |
| --- | --- | --- |
| 41 | [`HKsop.Example.marginal`](./HKsop.lean#L714-L717) | 任给方案和布尔值，分别看第一束和第二束，两者都能取到该值。各束的可取值范围无法区分这两个方案。 |
| 42 | [`HKsop.Example.complete_cases`](./HKsop.lean#L719-L721) | 两种设计器都满足递归覆盖。每个请求可选 `shared`，任一可达方案都可产生 `(false,false)`。 |
| 43 | [`HKsop.Example.choice_iff`](./HKsop.lean#L723-L744) | 只有 `careful` 通过安全性检查。`mixed` 可选 `separate`，进而产生异号结果 `(false,true)`。 |
| 44 | [`HKsop.Example.end_to_end`](./HKsop.lean#L746-L749) | 合用第 22、42、43 条，完整的 `verified` 成立当且仅当设计器为 `careful`。 |
