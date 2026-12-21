# HKsop Language

**[完整中文教程](README.zh-CN.md) · [离线互动页](tutorial.zh-CN.html) · [光路实算](optics.zh-CN.md) · [元件映射词典](maps.zh-CN.md) · [从目标反推旋钮与结构](control.zh-CN.md) · [一页定理](formal/recursive-closure.zh-CN.pdf) · [Lean 导读](formal/README.zh-CN.md)**

一束光怎样写成矢量？能把同一台装置调到哪些目标？如何验证一个会自动生成装置的设计器？中文教程从两束光的联合偏差出发，推到任意有限层的递归验收。互动页可下载后离线打开。

## From one beam to a designer

A **typed relation** $R:X\rightsquigarrow Y$ is a set of compatible input and output pairs. Each variable has a domain. Each port carries a named tuple of values in declared units and a reference frame. A function is the special case with exactly one output per input. A matrix describes a linear map in chosen coordinates.

A component, an optical assembly and a designer can all have this interface. What changes is the type of the output.

| Relation | Input | Output |
| --- | --- | --- |
| Optical component | Incident beam and settings | Joint outgoing beam state |
| Assembly | Declared operating condition | All ports and relevant engineering outcomes |
| Designer | Physical requirement | Complete plan, including structure and allowed control policy |
| Designer of designers | Requirement over requests | A designer whose possible answers all meet it |

### Connect

$$
(R_2\circ R_1)(x,y)\iff\exists z,\ R_1(x,z)\land R_2(z,y).
$$

Compose by sharing the **same** intermediate value. Parallel interfaces use products. Bind a shared actuator or disturbance once, rename private instances and hide internal variables only after joining the constraints. Chains compose associatively up to equality of relations. Keep the graph, instance identities and run witnesses to reopen an assembly. Two different graphs can have equal port behavior.

For example, an ideal 90 mW source feeding two successive splitters gives $90(r_1,(1-r_1)r_2,(1-r_1)(1-r_2))$ mW. Three equal outputs require $r_1=1/3$ and $r_2=1/2$. Tying the fractions together caps the second output at $90r(1-r)\le22.5$ mW. The [replay](optics.zh-CN.md) makes this change by binding both wave plates to one factor.

### Design

Build finite structures $d$ from a typed library and wiring rules. Each admits its own policies $\Pi(d)$, so the plan space is $K=\coprod_d\Pi(d)$. A plan $k=(d,\pi)$ commits to the hardware and a rule for acting on permitted observations. Let $B(k,x)$ give all outcomes of plan $k$ under condition $x$. Let $G(q,x)$ give those accepted by requirement $q$.

$$
\boxed{\mathsf D(B,G)(q)=
\{k\in K\mid\forall x,\ \varnothing\ne B(k,x)\subseteq G(q,x)\}}
$$

Require **coverage** of each promised input and **safety** of every possible outcome. Include failure outcomes explicitly. A missing model calls for an unresolved engineering verdict. A search that returns one valid plan gives a witness and may leave other solutions unexplored.

To see how forward and backward reasoning fit together, tag each outcome with its condition. Write $\widehat B(k)=\{(x,y)\mid y\in B(k,x)\}$. For a set of plans $A$ and goal $T$,

$$
\underbrace{\bigcup_{k\in A}\widehat B(k)}_{\text{forward image}}\subseteq T
\iff
A\subseteq\underbrace{\{k\mid\widehat B(k)\subseteq T\}}_{\text{greatest safe set}}.
$$

This adjunction characterizes [`safe`](formal/HKsop.lean#L25-L59). Intersect the safe set with the covered candidates to obtain strict design. An empty row passes inclusion vacuously.

### Recurse

A designer $h$ may return any plan in $H(h,q)$ for request $q$. Given a higher requirement $p$, set $S(p,q)=\mathsf D(B,G_p)(q)$. Apply the same rule again.

$$
T(p)=\{h\mid\forall q,\ \varnothing\ne H(h,q)\subseteq S(p,q)\}.
$$

[`HKsop.Stack.recursive_closure`](formal/HKsop.lean#L509-L514) proves that strict checking at each layer is equivalent to checking coverage of every reachable branch **and** testing all complete runs against the fully opened goal. A branch that returns no outcome can disappear on projection. Checking only final outputs would miss it.

The result applies to every finite stack over the supplied models and typed candidate families. It leaves model fidelity, calibration and termination of a search procedure as separate obligations.

## Reproduce

Run from a checkout. [`finite.py`](formal/finite.py) uses the Python standard library. It checks a two-beam example, an invisible failed branch and 21,952 finite instances of the adjunction. The general proofs in [`HKsop.lean`](formal/HKsop.lean) use Lean's built-in `Init`. The [toolchain pin](formal/lean-toolchain) is local to the proof directory.

```sh
python3 -B plugins/hksop-optics/hksop/language/formal/finite.py
cd plugins/hksop-optics/hksop/language/formal
lean --version
lean HKsop.lean
```

With Lean 4.8.0, all 44 `#print axioms` reports should say `does not depend on any axioms`. The [proof guide](formal/README.zh-CN.md) links each result to its declaration.

## Use the engine

The mathematical semantics above are broader than the executable HKSOP/0.7 graph format. The formal development is independent of the Python implementation.

| Task | Entry point |
| --- | --- |
| Write a graph and bind named ports | [Graph reference](../../skills/optical-design/references/language.md), [validator](core.py), [compiler](compiler.py) |
| Select a physical model | [Optical conventions](../../skills/optical-design/references/optics.md), [20 operation mappings](maps.zh-CN.md), [model registry](../library/models.py) |
| Check a tuning request | [Tuning reference](../../skills/optical-design/references/tuning.md), [contract validation](tuning.py) |
| Review a proposed installation | [Physical realization](../standards/realization.md) |
