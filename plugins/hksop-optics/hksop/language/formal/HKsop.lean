/-
HKsop   |   Components, systems and synthesis under one typed syntax
独立证明稿 1.0  ·  Lean 4.8.0  ·  只使用 Lean 自带的 Init
运行   lean HKsop.lean

阅读顺序
  (1) Rel, safe, adjunction          固定方案的全称验收
  (2) Net, meaning, inspect_beta     同一图语言与较低层方案的求值
  (3) synth, tower, tower_flat       设计器与端到端等价
  (4) repack, unpack                展开运行记录的互逆变换
  (5) Stack.recursive_closure        覆盖条件与完整运行一起进入统一定理
  (6) least, fold_unique             全部合法有限候选的递归定义与解释
  (7) Limits, Example               能力边界和双光束检验

关系的输入、输出可以是带类型的记录。k 保存选择权与观测策略。
Z 是逐工况记录的联合空间。方案的覆盖义务与关系包含分开。
本稿以已声明的输入类型为承诺域。每个实际可达分支的失败应在原模型中
显式记录，先过滤失败的模型无法由根部重新构造失败信息。
这里证明语义闭包。可终止的选解程序和实际物理模型另需论证。
-/

set_option autoImplicit false
namespace HKsop

abbrev Rel (X Y : Type) := X → Y → Prop
def Sub {X Y : Type} (F G : Rel X Y) : Prop := ∀ x y, F x y → G x y
def Same {X Y : Type} (F G : Rel X Y) : Prop := ∀ x y, F x y ↔ G x y
def seq {X Y Z : Type} (F : Rel X Y) (G : Rel Y Z) : Rel X Z :=
  fun x z => ∃ y, F x y ∧ G y z
def safe {Q K Z : Type} (B : Rel K Z) (G : Rel Q Z) : Rel Q K :=
  fun q k => ∀ z, B k z → G q z

section Laws
variable {K Q Z X Y : Type}

theorem adjunction (B : Rel K Z) (G : Rel Q Z) (R : Rel Q K) :
    Sub (seq R B) G ↔ Sub R (safe B G) := by
  constructor
  · intro h q k hr z hb
    exact h q z ⟨k, hr, hb⟩
  · intro h q z hz
    obtain ⟨k, hr, hb⟩ := hz
    exact h q k hr z hb

theorem greatest (B : Rel K Z) (G : Rel Q Z) :
    Sub (seq (safe B G) B) G ∧ (∀ R, Sub (seq R B) G → Sub R (safe B G)) :=
  ⟨(adjunction _ _ _).mpr (fun _ _ h => h), fun R => (adjunction _ _ R).mp⟩

theorem unique (B : Rel K Z) (G : Rel Q Z) (D : Rel Q K)
    (law : ∀ R, Sub (seq R B) G ↔ Sub R D) : Same D (safe B G) := by
  intro q k
  constructor
  · exact (adjunction B G D).mp ((law D).mpr (fun _ _ h => h)) q k
  · exact (law _).mp (greatest B G).1 q k

theorem staged (F : Rel X Y) (B : Rel Y Z) (G : Rel Q Z) :
    Same (safe (seq F B) G) (safe F (safe B G)) := by
  intro q x
  constructor
  · intro h y f z b
    exact h z ⟨y, f, b⟩
  · intro h z a
    obtain ⟨y, f, b⟩ := a
    exact h y f z b

-- 有输入而无结果不能依靠全称空真过关。先约束可接受的候选类型。
def Covered (B : Rel K (X × Y)) (k : K) := ∀ x : X, ∃ y : Y, B k (x,y)
def eligible (B : Rel K (X × Y)) : Rel {k // Covered B k} (X × Y) :=
  fun k => B k.val

theorem per_case (B : Rel K (X × Y)) (G : Rel Q (X × Y))
    (q : Q) (k : {k // Covered B k}) (h : safe (eligible B) G q k) :
    ∀ x : X, (∃ y : Y, B k.val (x,y)) ∧ (∀ y : Y, B k.val (x,y) → G q (x,y)) :=
  fun x => ⟨k.property x, fun y => h (x,y)⟩

end Laws

/- 良基的接线语法。局部盒子是严格子项。inspect 的参数可以是无限目录，
   但每个候选都来自更低的秩。K 是给定的代码类型，解码族并非全体 Net。
   若要有限序列化及实际运行，需另给可执行的类型、接线与目录描述。
   splice 只取一个共同赋值 h。实际接线的 left/right 选取相应端口，
   下面的逻辑定律对任意给定的有类型接线函数也成立。 -/
abbrev Library := Type → Type → Type
abbrev Model (P : Library) := ∀ {X Y : Type}, P X Y → Rel X Y

inductive Net (P : Library) : Nat → Type → Type → Type 1 where
  | atom {n X Y} : P X Y → Net P n X Y
  | wire {n} {X : Type} : Net P n X X
  | one {n} : Net P n Unit Unit
  | splice {n : Nat} {X Y H A B C D : Type}
      (f : Net P n A B) (g : Net P n C D)
      (left : X → Y → H → A × B) (right : X → Y → H → C × D) : Net P n X Y
  | test {n Q K Z} (b : Net P n K Z) (g : Net P n Q Z) : Net P n Q K
  | up {n X Y} (f : Net P n X Y) : Net P (n+1) X Y
  | inspect {n K X Y} (family : K → Net P n X Y) : Net P (n+1) K (X × Y)

section Syntax
variable {P : Library} {n : Nat} {X Y Z K Q : Type}

def meaning (m : Model P) : {j : Nat} → {A B : Type} → Net P j A B → Rel A B
  | _, _, _, .atom p => m p
  | _, _, _, .wire => fun x y => x = y
  | _, _, _, .one => fun _ _ => True
  | _, _, _, .splice f g l r => fun x y => ∃ h,
      meaning m f (l x y h).1 (l x y h).2 ∧ meaning m g (r x y h).1 (r x y h).2
  | _, _, _, .test b g => safe (meaning m b) (meaning m g)
  | _, _, _, .up f => meaning m f
  | _, _, _, .inspect family => fun k z => meaning m (family k) z.1 z.2

def chain (f : Net P n X Y) (g : Net P n Y Z) : Net P n X Z :=
  .splice (H := Y) f g (fun x _ y => (x,y)) (fun _ z y => (y,z))

def parallel {A B : Type} (f : Net P n X Y) (g : Net P n A B) :
    Net P n (X × A) (Y × B) :=
  .splice (H := Unit) f g (fun x y _ => (x.1,y.1)) (fun x y _ => (x.2,y.2))

def shift (g : Net P n (X × Y) Z) : Net P n X (Y × Z) :=
  .splice (H := Unit) g .one (fun x yz _ => ((x,yz.1), yz.2)) (fun _ _ _ => ((),()))

theorem chain_meaning (m : Model P) (f : Net P n X Y) (g : Net P n Y Z) :
    Same (meaning m (chain f g)) (seq (meaning m f) (meaning m g)) :=
  fun _ _ => Iff.rfl

theorem parallel_meaning {A B : Type} (m : Model P) (f : Net P n X Y)
    (g : Net P n A B) (x : X) (a : A) (y : Y) (b : B) :
    meaning m (parallel f g) (x,a) (y,b) ↔ meaning m f x y ∧ meaning m g a b := by
  constructor
  · rintro ⟨_, h⟩
    exact h
  · exact fun h => ⟨(), h⟩

theorem shift_meaning (m : Model P) (g : Net P n (X × Y) Z) (x : X) (y : Y) (z : Z) :
    meaning m (shift g) x (y,z) ↔ meaning m g (x,y) z := by
  constructor
  · rintro ⟨_, hg, _⟩
    exact hg
  · exact fun h => ⟨(), h, True.intro⟩

theorem inspect_beta (m : Model P) (d : K → Net P n X Y) (k : K) (x : X) (y : Y) :
    meaning m (.inspect d) k (x,y) ↔ meaning m (d k) x y :=
  Iff.rfl

theorem chain_assoc {A : Type} (m : Model P) (f : Net P n X Y)
    (g : Net P n Y Z) (h : Net P n Z A) :
    Same (meaning m (chain (chain f g) h)) (meaning m (chain f (chain g h))) := by
  intro x a
  constructor
  · rintro ⟨z, ⟨y, fx, gy⟩, hz⟩
    exact ⟨y, fx, z, gy, hz⟩
  · rintro ⟨y, fx, ⟨z, gy, hz⟩⟩
    exact ⟨z, ⟨y, fx, gy⟩, hz⟩

theorem wire_unit (m : Model P) (f : Net P n X Y) :
    Same (meaning m (chain .wire f)) (meaning m f) ∧
    Same (meaning m (chain f .wire)) (meaning m f) := by
  constructor
  · intro x y
    constructor
    · rintro ⟨a, e, h⟩
      have eq : x = a := e
      cases eq
      exact h
    · exact fun h => ⟨x, rfl, h⟩
  · intro x y
    constructor
    · rintro ⟨b, h, e⟩
      have eq : b = y := e
      cases eq
      exact h
    · exact fun h => ⟨y, h, rfl⟩

end Syntax

/- 设计由已有的 test 和 inspect 构成，没有新增“求出正确方案”的原子。-/
section Synthesis
variable {P : Library} {n : Nat} {X Y K Q A L : Type}

-- 策略与方案相关。允许的观测和因果性由给定的 Policy 类型规定。
abbrev Plan {D : Type} (Policy : D → Type) := (d : D) × Policy d

-- 固定一个决定规则，相同可见信息无法导致不同动作。
theorem same_observation {E O U : Type} (obs : E → O) (act : O → U)
    (e e' : E) (h : obs e = obs e') : act (obs e) = act (obs e') :=
  congrArg act h

def synth (d : K → Net P n X Y) (g : Net P n Q (X × Y)) :
    Net P (n+1) Q K :=
  .test (.inspect d) (.up g)

theorem synth_spec (m : Model P) (d : K → Net P n X Y)
    (g : Net P n Q (X × Y)) (q : Q) (k : K) :
    meaning m (synth d g) q k ↔
      ∀ x y, meaning m (d k) x y → meaning m g q (x,y) := by
  constructor
  · exact fun h x y => h (x,y)
  · exact fun h z => h z.1 z.2

-- 把局部请求 q 连同候选 k 记入上层结果。a 是对整个设计器的要求。
def tower (d : K → Net P n X Y) (h : L → Net P (n+1) Q K)
    (g : Net P n (A × Q) (X × Y)) : Net P (n+2) A L :=
  synth h (shift (synth d g))

theorem tower_spec (m : Model P) (d : K → Net P n X Y)
    (h : L → Net P (n+1) Q K) (g : Net P n (A × Q) (X × Y)) (a : A) (l : L) :
    meaning m (tower d h g) a l ↔
      ∀ q k, meaning m (h l) q k →
        ∀ x y, meaning m (d k) x y → meaning m g (a,q) (x,y) := by
  refine (synth_spec m h (shift (synth d g)) a l).trans ?_
  constructor
  · intro pass q k hk
    exact (synth_spec m d g (a,q) k).mp
      ((shift_meaning m (synth d g) a q k).mp (pass q k hk))
  · intro pass q k hk
    exact (shift_meaning m (synth d g) a q k).mpr
      ((synth_spec m d g (a,q) k).mpr (pass q k hk))

-- 左边逐层验收。右边先把候选生成器接到执行关系，再做一次验收。
theorem tower_flat (m : Model P) (d : K → Net P n X Y)
    (h : L → Net P (n+1) Q K) (g : Net P n (A × Q) (X × Y)) :
    Same (meaning m (tower d h g))
      (meaning m (synth (fun l => chain (h l) (.inspect d)) (.up (shift g)))) := by
  intro a l
  refine (tower_spec m d h g a l).trans ?_
  refine Iff.trans ?_ (synth_spec m (fun j => chain (h j) (.inspect d)) (.up (shift g)) a l).symm
  constructor
  · intro pass q z hz
    obtain ⟨k, hk, hr⟩ := (chain_meaning m _ _ q z).mp hz
    exact (shift_meaning m g a q z).mpr (pass q k hk z.1 z.2 hr)
  · intro pass q k hk x y hr
    apply (shift_meaning m g a q (x,y)).mp
    apply pass q (x,y)
    exact (chain_meaning m _ _ q (x,y)).mpr ⟨k, hk, hr⟩

end Synthesis

/- 下列 Stack 只用来对任意有限层数作归纳。每个层次都翻译为同一种 Net。
   它不增添原子，也不规定元件个数。-/
inductive Stack (P : Library) : Nat → Type → Type → Type 1 where
  | base {n X Y Q K} (d : K → Net P n X Y)
      (g : Net P n Q (X × Y)) : Stack P (n+1) Q K
  | step {n A Q K L} (t : Stack P n (A × Q) K)
      (h : L → Net P n Q K) : Stack P (n+1) A L

namespace Stack
variable {P : Library} {n : Nat} {Q K : Type}

def build : {j : Nat} → {A B : Type} → Stack P j A B → Net P j A B
  | _, _, _, .base d g => synth d g
  | _, _, _, .step t h => synth h (shift (build t))

-- 直接写出贯通所有层的物理要求。此定义不调用 synth 或 test。
def passes (m : Model P) : {j : Nat} → {A B : Type} → Stack P j A B → Rel A B
  | _, _, _, .base d g => fun q k =>
      ∀ x y, meaning m (d k) x y → meaning m g q (x,y)
  | _, _, _, .step t h => fun a l =>
      ∀ q k, meaning m (h l) q k → passes m t (a,q) k

theorem all_depth (m : Model P) (t : Stack P n Q K) :
    Same (meaning m (build t)) (passes m t) := by
  induction t with
  | base d g => exact synth_spec m d g
  | step t h ih =>
    intro a l
    refine (synth_spec m h (shift (build t)) a l).trans ?_
    constructor
    · intro pass q k hk
      exact (ih (a,q) k).mp ((shift_meaning m (build t) a q k).mp (pass q k hk))
    · intro pass q k hk
      exact (shift_meaning m (build t) a q k).mpr ((ih (a,q) k).mpr (pass q k hk))

end Stack

/- 运行记录与端口行为。一个盒子在内部保存共享赋值和两个子见证。
   test 的全称量词留在原位，展开接线没有把它改成存在量词。 -/
section Records
variable {P : Library} {n : Nat} {X Y Z : Type}

def Run (m : Model P) : {n : Nat} → {X Y : Type} → Net P n X Y → X → Y → Type
  | _, _, _, .atom p => fun x y => PLift (m p x y)
  | _, _, _, .wire => fun x y => PLift (x = y)
  | _, _, _, .one => fun _ _ => Unit
  | _, _, _, .splice f g l r => fun x y => (h : _) ×
      (Run m f (l x y h).1 (l x y h).2 × Run m g (r x y h).1 (r x y h).2)
  | _, _, _, .test b g => fun q k => PLift (safe (meaning m b) (meaning m g) q k)
  | _, _, _, .up f => Run m f
  | _, _, _, .inspect family => fun k z => Run m (family k) z.1 z.2

theorem support (m : Model P) (f : Net P n X Y) :
    ∀ x y, Nonempty (Run m f x y) ↔ meaning m f x y := by
  induction f with
  | atom p =>
    intro x y
    constructor
    · rintro ⟨⟨h⟩⟩
      exact h
    · exact fun h => ⟨⟨h⟩⟩
  | wire => exact fun _ _ => ⟨fun ⟨⟨h⟩⟩ => h, fun h => ⟨⟨h⟩⟩⟩
  | one => exact fun _ _ => ⟨fun _ => True.intro, fun _ => ⟨()⟩⟩
  | splice f g l r hf hg =>
    intro x y
    constructor
    · rintro ⟨⟨h, a, b⟩⟩
      exact ⟨h, (hf _ _).mp ⟨a⟩, (hg _ _).mp ⟨b⟩⟩
    · rintro ⟨h, f1, g1⟩
      obtain ⟨a⟩ := (hf _ _).mpr f1
      obtain ⟨b⟩ := (hg _ _).mpr g1
      exact ⟨⟨h, a, b⟩⟩
  | test b g _ _ =>
    intro q k
    constructor
    · rintro ⟨⟨h⟩⟩
      exact h
    · exact fun h => ⟨⟨h⟩⟩
  | up _ ih => exact ih
  | inspect _ ih => exact fun k z => ih k z.1 z.2

theorem chain_record (m : Model P) (f : Net P n X Y) (g : Net P n Y Z) (x : X) (z : Z) :
    Run m (chain f g) x z = ((y : Y) × (Run m f x y × Run m g y z)) := rfl

theorem inspect_record {K : Type} (m : Model P) (d : K → Net P n X Y)
    (k : K) (x : X) (y : Y) :
    Run m (.inspect d) k (x,y) = Run m (d k) x y := rfl

-- I 是实例路径，H 是公共赋值，D i 是实例 i 独有的内部赋值。
variable {I H : Type} {D : I → Type} {W : (i : I) → H → D i → Type}

abbrev Packed (D : I → Type) (W : (i : I) → H → D i → Type) :=
  (h : H) × ((i : I) → (d : D i) × W i h d)
abbrev Flat (D : I → Type) (W : (i : I) → H → D i → Type) :=
  (hd : H × ((i : I) → D i)) × ((i : I) → W i hd.1 (hd.2 i))

def unpack (a : Packed D W) : Flat D W :=
  ⟨(a.1, fun i => (a.2 i).1), fun i => (a.2 i).2⟩

def repack (a : Flat D W) : Packed D W :=
  ⟨a.1.1, fun i => ⟨a.1.2 i, a.2 i⟩⟩

theorem repack_unpack (a : Packed D W) : repack (unpack a) = a := rfl
theorem unpack_repack (a : Flat D W) : unpack (repack a) = a := rfl

end Records

/- 分层完备性。逐候选、逐输入检查覆盖，只要设计器可能给出的方案
   存在漏测工况，该设计器就不具有本证明所需的覆盖条件。-/
namespace Stack
variable {P : Library} {n : Nat} {Q K : Type}

def coverage (m : Model P) : {j : Nat} → {A B : Type} → Stack P j A B → B → Prop
  | _, _, _, .base d _ => fun k => ∀ x, ∃ y, meaning m (d k) x y
  | _, _, _, .step t h => fun l => ∀ q,
      (∃ k, meaning m (h l) q k) ∧
      ∀ k, meaning m (h l) q k → coverage m t k

def verified (m : Model P) : {j : Nat} → {A B : Type} → Stack P j A B → Rel A B
  | _, _, _, .base d g => fun q k => ∀ x,
      (∃ y, meaning m (d k) x y) ∧
      ∀ y, meaning m (d k) x y → meaning m g q (x,y)
  | _, _, _, .step t h => fun a l => ∀ q,
      (∃ k, meaning m (h l) q k) ∧
      ∀ k, meaning m (h l) q k → verified m t (a,q) k

theorem covered_all_depth (m : Model P) (t : Stack P n Q K) :
    ∀ q k, verified m t q k ↔ coverage m t k ∧ meaning m (build t) q k := by
  induction t with
  | base d g =>
    intro q k
    constructor
    · intro v
      exact ⟨fun x => (v x).1, (synth_spec m d g q k).mpr (fun x => (v x).2)⟩
    · rintro ⟨c,w⟩ x
      exact ⟨c x, (synth_spec m d g q k).mp w x⟩
  | step t h ih =>
    intro a l
    constructor
    · intro v
      constructor
      · exact fun q => ⟨(v q).1, fun k r => ((ih (a,q) k).mp ((v q).2 k r)).1⟩
      · apply (synth_spec m h (shift (build t)) a l).mpr
        intro q k r
        apply (shift_meaning m (build t) a q k).mpr
        exact ((ih (a,q) k).mp ((v q).2 k r)).2
    · rintro ⟨c,w⟩ q
      refine ⟨(c q).1, ?_⟩
      intro k r
      apply (ih (a,q) k).mpr
      refine ⟨(c q).2 k r, ?_⟩
      exact (shift_meaning m (build t) a q k).mp
        ((synth_spec m h (shift (build t)) a l).mp w q k r)

end Stack

/- 一次验收的构造。在语法内编译出两张图，一张逐层接线，一张移交请求标签。
   不消去覆盖义务。每个被选中的下层代码都保存在 Run 里。-/
namespace Stack
variable {P : Library} {n : Nat} {A Q K L : Type}

structure Opened (P : Library) (n : Nat) (Q K : Type) where
  Z : Type
  flow : Net P n K Z
  goal : Net P n Q Z

def extend (b : Opened P n (A × Q) K) (h : L → Net P n Q K) :
    Opened P (n+1) A L where
  Z := Q × b.Z
  flow := .splice (H := K) (.inspect h) (.up b.flow)
      (fun l qz k => (l,(qz.1,k))) (fun _ qz k => (k,qz.2))
  goal := .up (shift b.goal)

def openAll : {j : Nat} → {X Y : Type} → Stack P j X Y → Opened P j X Y
  | _, _, _, .base d g => ⟨_, .inspect d, .up g⟩
  | _, _, _, .step t h => extend (openAll t) h

theorem step_record (m : Model P) (t : Stack P n (A × Q) K)
    (h : L → Net P n Q K) (l : L) (q : Q) (z : t.openAll.Z) :
    Run m (openAll (.step t h)).flow l (q,z) =
      ((k : K) × (Run m (h l) q k × Run m t.openAll.flow k z)) := rfl

def once (t : Stack P n Q K) : Net P n Q K :=
  .test t.openAll.flow t.openAll.goal

theorem open_all_spec (m : Model P) (t : Stack P n Q K) :
    Same (meaning m t.once) (passes m t) := by
  induction t with
  | base d g => exact synth_spec m d g
  | step t h ih =>
    intro a l
    constructor
    · intro ok q k hk
      apply (ih (a,q) k).mp
      intro z hz
      exact (shift_meaning m t.openAll.goal a q z).mp (ok (q,z) ⟨k, hk, hz⟩)
    · intro ok qz hw
      obtain ⟨k,hk,hz⟩ := hw
      apply (shift_meaning m t.openAll.goal a qz.1 qz.2).mpr
      exact (ih (a,qz.1) k).mpr (ok qz.1 k hk) qz.2 hz

theorem once_eq (m : Model P) (t : Stack P n Q K) :
    Same (meaning m t.build) (meaning m t.once) :=
  fun q k => (all_depth m t q k).trans (open_all_spec m t q k).symm

theorem verified_runs (m : Model P) (t : Stack P n Q K) (q : Q) (k : K) :
    verified m t q k ↔ coverage m t k ∧
      (∀ z, Run m t.openAll.flow k z → meaning m t.openAll.goal q z) := by
  refine (covered_all_depth m t q k).trans ?_
  constructor
  · rintro ⟨cov,pass⟩
    exact ⟨cov, fun z r => (once_eq m t q k).mp pass z
      ((support m t.openAll.flow k z).mp ⟨r⟩)⟩
  · rintro ⟨cov,pass⟩
    refine ⟨cov, (once_eq m t q k).mpr ?_⟩
    intro z hz
    obtain ⟨r⟩ := (support m t.openAll.flow k z).mpr hz
    exact pass z r

end Stack

/- 强验收也能用原语法写出。先投影出有运行的输入，再用 test 检查覆盖。
   这一步没有把未知或无运行改写成已证无解。-/
section Strict
variable {P : Library} {n : Nat} {X Y Q K : Type}

def strictSynth (d : K → Net P n X Y) (g : Net P n Q (X × Y)) :
    Net P (n+1) Q K :=
  let allX : Net P (n+1) Unit X :=
    .splice (H := Unit) .one .one (fun _ _ _ => ((),())) (fun _ _ _ => ((),()))
  let dom : Net P (n+1) K X :=
    .splice (H := Y) (.inspect d) .one (fun k x y => (k,(x,y))) (fun _ _ _ => ((),()))
  .splice (H := Unit) (.test allX dom) (synth d g)
    (fun _ k _ => (k,())) (fun q k _ => (q,k))

theorem strictSynth_spec (m : Model P) (d : K → Net P n X Y)
    (g : Net P n Q (X × Y)) (q : Q) (k : K) :
    meaning m (strictSynth d g) q k ↔ ∀ x,
      (∃ y, meaning m (d k) x y) ∧
      ∀ y, meaning m (d k) x y → meaning m g q (x,y) := by
  constructor
  · rintro ⟨_, cv, ok⟩ x
    obtain ⟨y, hy, _⟩ := cv x ⟨(), True.intro, True.intro⟩
    exact ⟨⟨y,hy⟩, (synth_spec m d g q k).mp ok x⟩
  · intro h
    refine ⟨(), ?_, (synth_spec m d g q k).mpr (fun x => (h x).2)⟩
    intro x _
    obtain ⟨y, hy⟩ := (h x).1
    exact ⟨y, hy, True.intro⟩

namespace Stack

def buildChecked : {j : Nat} → {A B : Type} → Stack P j A B → Net P j A B
  | _, _, _, .base d g => strictSynth d g
  | _, _, _, .step t h => strictSynth h (shift (buildChecked t))

theorem buildChecked_spec (m : Model P) (t : Stack P n Q K) :
    Same (meaning m (buildChecked t)) (verified m t) := by
  induction t with
  | base d g => exact strictSynth_spec m d g
  | step t h ih =>
    intro a l
    refine (strictSynth_spec m h (shift (buildChecked t)) a l).trans ?_
    constructor
    · intro p q
      refine ⟨(p q).1, ?_⟩
      intro k hk
      exact (ih (a,q) k).mp ((shift_meaning m (buildChecked t) a q k).mp ((p q).2 k hk))
    · intro p q
      refine ⟨(p q).1, ?_⟩
      intro k hk
      exact (shift_meaning m (buildChecked t) a q k).mpr ((ih (a,q) k).mpr ((p q).2 k hk))

-- 主定理。左边是普通 Net，右边是保留覆盖条件的全部端到端执行记录。
theorem recursive_closure (m : Model P) (t : Stack P n Q K) (q : Q) (k : K) :
    meaning m (buildChecked t) q k ↔ coverage m t k ∧
      (∀ z, Run m t.openAll.flow k z → meaning m t.openAll.goal q z) :=
  (buildChecked_spec m t q k).trans (verified_runs m t q k)

end Stack
end Strict

/- 小类型目录的具体构造。I 标识接口，Leaf i 是合法原件标签，
   Link i j k 是把两张子图接成目标接口 k 的允许规则与绑定数据。
   每个构造都有限，所有构造合起来不要求统一的大小上界。
   这是一种可选的候选数据格式，解释后仍为 Net。-/
section Trees
variable {I : Type} {Leaf : I → Type} {Link : I → I → I → Type}

inductive Code (Leaf : I → Type) (Link : I → I → I → Type) : I → Type where
  | part {i} (a : Leaf i) : Code Leaf Link i
  | join {i j k} (r : Link i j k) (l : Code Leaf Link i)
      (v : Code Leaf Link j) : Code Leaf Link k

-- 闭包最小性。若一个性质包含所有原件，且在每条规则下保持，就覆盖所有构造。
theorem least (C : {i : I} → Code Leaf Link i → Prop)
    (start : ∀ {i} (x : Leaf i), C (.part x))
    (step : ∀ {i j k} (r : Link i j k) (l : Code Leaf Link i) (v : Code Leaf Link j),
      C l → C v → C (.join r l v)) {i : I} (t : Code Leaf Link i) : C t := by
  induction t with
  | part x => exact start x
  | join r l v hl hv => exact step r l v hl hv

variable {V : I → Type 1}
  (part : ∀ {i}, Leaf i → V i)
  (link : ∀ {i j k}, Link i j k → V i → V j → V k)

def fold : {i : I} → Code Leaf Link i → V i
  | _, .part x => part x
  | _, .join r l v => link r (fold l) (fold v)

theorem fold_unique (read : ∀ {i}, Code Leaf Link i → V i)
    (onPart : ∀ {i} (a : Leaf i), read (.part a) = part a)
    (onJoin : ∀ {i j k} (r : Link i j k) (l : Code Leaf Link i) (v : Code Leaf Link j),
        read (.join r l v) = link r (read l) (read v))
    {i : I} (t : Code Leaf Link i) :
    read t = fold (Leaf := Leaf) (Link := Link) (V := V) part link t := by
  induction t with
  | part a => exact onPart a
  | join r l v hl hv =>
    exact (onJoin r l v).trans ((congrArg (fun u => link r u (read v)) hl).trans
      (congrArg (link r (fold (Leaf := Leaf) (Link := Link) (V := V) part link l)) hv))

-- K 可取整个给定规则库生成的有限结构族。解释器对代码作结构递归。
theorem all_finite_designs {P : Library} {n : Nat} {X Y : I → Type}
    (m : Model P) (prim : ∀ {i}, Leaf i → Net P n (X i) (Y i))
    (plug : ∀ {i j k}, Link i j k → Net P n (X i) (Y i) →
      Net P n (X j) (Y j) → Net P n (X k) (Y k))
    {Q : Type} {i : I} (g : Net P n Q (X i × Y i)) (q : Q) (t : Code Leaf Link i) :
    let read := @fold I Leaf Link (fun j => Net P n (X j) (Y j)) prim plug i
    meaning m (strictSynth read g) q t ↔ ∀ x,
      (∃ y, meaning m (read t) x y) ∧
      ∀ y, meaning m (read t) x y → meaning m g q (x,y) :=
  strictSynth_spec m _ g q t

end Trees

/- 为每个正整数深度构造一个合格的示例。-/
namespace Stack
variable {P : Library}
def levels : {j : Nat} → {A B : Type} → Stack P j A B → Nat
  | _, _, _, .base _ _ => 1
  | _, _, _, .step t _ => levels t + 1

def sample (P : Library) : (n : Nat) → (Q : Type) → Stack P (n+1) Q Unit
  | 0, _ => .base (fun _ => .one)
      (.splice (H := Unit) .one .one (fun _ _ _ => ((),())) (fun _ _ _ => ((),())))
  | i+1, A => .step (sample P i (A × Unit)) (fun _ => .one)

theorem arbitrary_depth (m : Model P) (n : Nat) (Q : Type) :
    levels (sample P n Q) = n+1 ∧ ∀ q, verified m (sample P n Q) q () := by
  induction n generalizing Q with
  | zero =>
    exact ⟨rfl, fun _ _ => ⟨⟨(), True.intro⟩, fun _ _ => ⟨(), True.intro, True.intro⟩⟩⟩
  | succ n ih =>
    obtain ⟨dep, ok⟩ := ih (Q × Unit)
    refine ⟨congrArg Nat.succ dep, ?_⟩
    intro q u
    exact ⟨⟨(), True.intro⟩, fun _ _ => ok (q,u)⟩

end Stack

section Limits

-- 即使用同一个候选，也要同时检验并列的目标。
theorem same_plan {K Q Z : Type} (B : Rel K Z) (G₁ G₂ : Rel Q Z) (q : Q) (k : K) :
    safe B (fun p z => G₁ p z ∧ G₂ p z) q k ↔
    safe B G₁ q k ∧ safe B G₂ q k := by
  constructor
  · exact fun h => ⟨fun z r => (h z r).1, fun z r => (h z r).2⟩
  · exact fun h z r => ⟨h.1 z r, h.2 z r⟩

-- 增加一个坏结果能使原本合格的方案被剔除。
theorem safe_not_monotone :
    ∃ (B₀ B₁ G : Rel Unit Bool), Sub B₀ B₁ ∧ ¬ Sub (safe B₀ G) (safe B₁ G) := by
  refine ⟨fun _ b => b = false, fun _ _ => True, fun _ b => b = false,
          fun _ _ _ => True.intro, ?_⟩
  intro h
  have bad : true = false := h () () (fun _ e => e) true True.intro
  cases bad

-- 无法用同一个 U 无遗漏地编码 U 上的所有要求。
theorem no_universal_decoder (U : Type) (read : U → U → Prop) :
    ¬ (∀ p : U → Prop, ∃ u, ∀ v, read u v ↔ p v) := by
  intro all
  obtain ⟨u,h⟩ := all (fun v => ¬ read v v)
  have no : ¬ read u u := fun yes => (h u).mp yes yes
  exact no ((h u).mpr no)

end Limits

/- 单靠原子放宽时单调的接线，无法对任意模型统一表达保证型反求。 -/
def Positive {P : Library} : {n : Nat} → {X Y : Type} → Net P n X Y → Prop
  | _, _, _, .splice f g _ _ => Positive f ∧ Positive g
  | _, _, _, .test _ _ => False
  | _, _, _, .up f => Positive f
  | _, _, _, .inspect d => ∀ k, Positive (d k)
  | _, _, _, _ => True

theorem positive_mono {P : Library} {n : Nat} {X Y : Type}
    (f : Net P n X Y) (m m' : Model P)
    (le : ∀ {A B : Type} (p : P A B), Sub (m p) (m' p)) :
    Positive f → Sub (meaning m f) (meaning m' f) := by
  induction f with
  | atom p => exact fun _ => le p
  | wire => exact fun _ _ _ h => h
  | one => exact fun _ _ _ h => h
  | splice f g _ _ ihf ihg =>
    intro pos x y h
    obtain ⟨w, hf, hg⟩ := h
    exact ⟨w, ihf pos.1 _ _ hf, ihg pos.2 _ _ hg⟩
  | test _ _ _ _ => exact fun pos => False.elim pos
  | up _ ih => exact ih
  | inspect _ ih => exact fun pos k z => ih k (pos k) z.1 z.2

theorem no_positive_safe {P : Library}
    (m : Rel Unit Bool → Rel Unit Bool → Model P)
    (mono : ∀ G B C, Sub B C → ∀ {X Y : Type} (p : P X Y), Sub (m G B p) (m G C p)) :
    ¬ (∀ G, ∃ n, ∃ f : Net P n Unit Unit, Positive f ∧
       ∀ B, Same (meaning (m G B) f) (safe B G)) := by
  obtain ⟨B, C, G, h, bad⟩ := safe_not_monotone
  intro all
  obtain ⟨_, f, pos, e⟩ := all G
  exact bad fun x y t => (e C x y).mp
    (positive_mono f (m G B) (m G C) (mono G B C h) pos x y ((e B x y).mpr t))

/- 即使两个壳的端口值完全相同，也未必能由一个壳的内部记录还原另一个壳。-/
theorem same_not_records {P : Library} (m : Model P) :
    ∃ f g : Net P 0 Unit Unit, Same (meaning m f) (meaning m g) ∧
      ¬ ∃ (dec : Run m g () () → Run m f () ()) (enc : Run m f () () → Run m g () ()),
        ∀ r, enc (dec r) = r := by
  let g : Net P 0 Unit Unit :=
    .splice (H := Bool) .one .one (fun _ _ _ => ((),())) (fun _ _ _ => ((),()))
  refine ⟨.one, g, ?_, ?_⟩
  · exact fun _ _ => ⟨fun _ => ⟨false, True.intro, True.intro⟩, fun _ => True.intro⟩
  · rintro ⟨dec, enc, inv⟩
    let p : Run m g () () := ⟨false, (), ()⟩
    let q : Run m g () () := ⟨true, (), ()⟩
    have hu : dec p = dec q := rfl
    have eq := (inv p).symm.trans ((congrArg enc hu).trans (inv q))
    have bad : false = true := congrArg (fun r : Run m g () () => r.1) eq
    cases bad

/- 逐输入总性在隐藏候选前检查。两个候选 true 和 false 中只有 true 有运行。
   直接消去候选以后的关系看似既有输出又完全合格。 -/
theorem lost_branch :
    ∃ (h : Rel Unit Bool) (d : Rel Bool Unit),
      (∀ q, ∃ y, seq h d q y) ∧
      (∀ q y, seq h d q y → y = ()) ∧
      ¬ (∀ q k, h q k → ∃ y, d k y) := by
  refine ⟨fun _ _ => True, fun k _ => k = true, ?_, ?_, ?_⟩
  · exact fun _ => ⟨(), true, True.intro, rfl⟩
  · exact fun _ _ _ => rfl
  · intro h
    obtain ⟨_, bad⟩ := h () false True.intro
    cases bad

/- 两束光的偏差符号。两个方案每个输出都允许正负两种符号，
   但只有共享误差方案保证符号相同。设计器若可能交出另一方案也不合格。 -/
namespace Example

inductive PlanID where | shared | separate
inductive Maker where | careful | mixed
inductive Prim : Library where
  | apparatus (k : PlanID) : Prim Unit (Bool × Bool)
  | goal : Prim (Unit × Unit) (Unit × (Bool × Bool))
  | generate (h : Maker) : Prim Unit PlanID

def model : Model Prim
  | _, _, .apparatus k => fun _ y => k = .separate ∨ y.1 = y.2
  | _, _, .goal => fun _ z => z.2.1 = z.2.2
  | _, _, .generate h => fun _ k => h = .mixed ∨ k = .shared

def apparatus (k : PlanID) : Net Prim 0 Unit (Bool × Bool) := .atom (.apparatus k)
def goal : Net Prim 0 (Unit × Unit) (Unit × (Bool × Bool)) := .atom .goal
def generator (h : Maker) : Net Prim 1 Unit PlanID := .atom (.generate h)
def task : Stack Prim 2 Unit Maker := .step (.base apparatus goal) generator

theorem marginal (k : PlanID) (b : Bool) :
    (∃ c, meaning model (apparatus k) () (b,c)) ∧
    (∃ c, meaning model (apparatus k) () (c,b)) :=
  ⟨⟨b, Or.inr rfl⟩, ⟨b, Or.inr rfl⟩⟩

theorem complete_cases (h : Maker) : Stack.coverage model task h := by
  intro q
  exact ⟨⟨.shared, Or.inr rfl⟩, fun _ _ _ => ⟨(false,false), Or.inr rfl⟩⟩

theorem choice_iff (h : Maker) : meaning model task.build () h ↔ h = .careful := by
  refine (tower_spec model apparatus generator goal () h).trans ?_
  constructor
  · intro sound
    cases h with
    | careful => rfl
    | mixed =>
      have bad : false = true :=
        sound () .separate (Or.inl rfl) () (false,true) (Or.inl rfl)
      cases bad
  · intro e
    cases e
    intro q k hk x y hy
    have hk' : Maker.careful = .mixed ∨ k = .shared := hk
    cases hk' with
    | inl impossible => cases impossible
    | inr only =>
      cases only
      have hy' : PlanID.shared = .separate ∨ y.1 = y.2 := hy
      cases hy' with
      | inl impossible => cases impossible
      | inr same => exact same

theorem end_to_end (h : Maker) : Stack.verified model task () h ↔ h = .careful := by
  refine (Stack.covered_all_depth model task () h).trans ?_
  exact ⟨fun v => (choice_iff h).mp v.2,
         fun e => ⟨complete_cases h, (choice_iff h).mpr e⟩⟩

end Example

/- 所有定理的公理依赖检查。 -/
#print axioms adjunction
#print axioms greatest
#print axioms unique
#print axioms staged
#print axioms per_case
#print axioms chain_meaning
#print axioms parallel_meaning
#print axioms shift_meaning
#print axioms inspect_beta
#print axioms chain_assoc
#print axioms wire_unit
#print axioms same_observation
#print axioms synth_spec
#print axioms tower_spec
#print axioms tower_flat
#print axioms Stack.all_depth
#print axioms support
#print axioms chain_record
#print axioms inspect_record
#print axioms repack_unpack
#print axioms unpack_repack
#print axioms Stack.covered_all_depth
#print axioms Stack.step_record
#print axioms Stack.open_all_spec
#print axioms Stack.once_eq
#print axioms Stack.verified_runs
#print axioms strictSynth_spec
#print axioms Stack.buildChecked_spec
#print axioms Stack.recursive_closure
#print axioms least
#print axioms fold_unique
#print axioms all_finite_designs
#print axioms Stack.arbitrary_depth
#print axioms same_plan
#print axioms safe_not_monotone
#print axioms no_universal_decoder
#print axioms positive_mono
#print axioms no_positive_safe
#print axioms same_not_records
#print axioms lost_branch
#print axioms Example.marginal
#print axioms Example.complete_cases
#print axioms Example.choice_iff
#print axioms Example.end_to_end

end HKsop
