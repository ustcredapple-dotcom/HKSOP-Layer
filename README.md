<div align="center">

# HKSOP-Layer

**Optical design tools for AI agents**

English · [简体中文](README.zh-CN.md)

[![Verify](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml/badge.svg)](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio-166963)](plugins/hksop-optics/mcp.json)

[Install](#install) · [Language](https://github.com/ustcredapple-dotcom/HKSOP-Language/blob/main/docs/README.md) · [Run a design](#run-a-design) · [Tool map](#tool-map) · [Library and standards](#library-and-standards) · [Architecture](#architecture) · [Verification](#verification)

</div>

Give an agent the input beam, target outputs and constraints. It proposes optical graphs. HKSOP computes their behavior, searches for shared settings, checks the layout and returns evidence the agent can use to revise the design.

**Starting with an output intent and a STEP frame?** Use `hksop bench outputs.hksop.json --frame frame.step --bundle review` followed by `hksop verify review`. Open `review/index.html` for the design evidence and `review/view.html` for the interactive assembly. Requires the CAD extra. The [local workflow](docs/bench.zh-CN.md) runs the same inventory and Creator handoff. Inspect optical residuals and physical holds separately.

**Physical builds use one station inventory.** Layer keeps compatible kits and automatically sends every gap to the pinned local Creator. It reads the original LX7, AI21 and L50 models back at their station coordinates. For a complete machine run `hksop assemble docs/examples/assembly.json --bundle checked --render model` then `hksop verify checked --model model`. See the [input format and review states](docs/assembly.zh-CN.md) and [single-board example](docs/adjustable-modules.zh-CN.md). Review models stay on hold.

![Ideal 399 nm fiber fan-out with three independent power controls](docs/optical-path.svg)

> **Why three controls?** Splitting 100 mW among three lossless outputs leaves two independent power ratios. To vary any output while holding the others fixed, the example adds adjustable attenuation and accounts for the rejected light. The local power Jacobian reaches rank 3.

## Layer orchestrates layout and enforces engineering standards

**A fixed optical target can require motorized realignment.** Test recovery from measured drift between runs, then hold the correction across shots. Only one ratio axis may need to move during a three-output scan. Try the [two-mirror recovery example](docs/examples/realignment.py). See [operating requirements](plugins/hksop-optics/hksop/standards/engineering/operation.md), [the four-shot PM example](docs/operating-points.zh-CN.md) and [20 cold-atom dissertations](docs/cold-atom-optics.zh-CN.md) (in Chinese).

**The design ends at the delivered optical field.** Work back from optical targets at the specified ports or region. Freeze alignment, replay the sequence on time and check each installed optic at every visit. Leave sample response to the experiment. See [incidence and aperture checks](plugins/hksop-optics/hksop/standards/engineering/aperture.md).

Start with a [registered mirror](docs/examples/standard-mirror.json) or a [three-output fiber design](docs/examples/standard-fiber.json). See [the runnable examples](docs/architecture.zh-CN.md) and [HKsop board rules](plugins/hksop-optics/hksop/standards/engineering/assembly.md). A layout needs real kit bindings to establish mounting. Nominal power, assigned holes and alignment range have separate checks.

[Four-project walkthrough in Chinese](docs/architecture.zh-CN.md) · [Named matrix input](docs/examples/pair-design.json) · [Alignment standard](plugins/hksop-optics/hksop/standards/engineering/coupling.md)

[Language](https://github.com/ustcredapple-dotcom/HKSOP-Language) defines the math. [Library](https://github.com/ustcredapple-dotcom/HKSOP-Library) owns component facts. [Creator](https://github.com/ustcredapple-dotcom/HKSOP-Creator) delivers a complete STEP and a mapping. Layer selects and connects modules, checks engineering constraints, revises layouts and draws a board. [Planner](https://github.com/ustcredapple-dotcom/HKSOP-Planner) supplies optional upstream spatial boundaries.

**Check power and alignment separately.** Each default branch receives two steering mirrors after its last power gate. The example has power rank 3 and spatial rank 12. Transmitted and reflected PBS exits and the receiver mounts have distinct error budgets. Until those are supplied, joint alignment remains `unknown`. Compare the [shared pair](docs/examples/shared-pair.json) with the [reference plus two local pairs](docs/examples/reference-and-branches.json).

## Install

Python 3.11+ and an AI host run the local stdio plugin. Git is required at install time to fetch pinned Language and Library revisions. For STEP projection and assembly, install the optional CAD extra in the interpreter used by the host.

**Codex** · Install the engine and pinned dependencies into the host's `python3` environment before enabling the marketplace plugin.

```sh
python3 -m pip install "git+https://github.com/ustcredapple-dotcom/HKSOP-Layer.git"
codex plugin marketplace add ustcredapple-dotcom/HKSOP-Layer
codex plugin add hksop-optics@hksop
```

**Other MCP clients** · Install the engine into a virtual environment.

```sh
git clone https://github.com/ustcredapple-dotcom/HKSOP-Layer.git
cd HKSOP-Layer
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Use the absolute path to the installed `hksop` executable. On Windows it is `.venv\Scripts\hksop.exe`.

```json
{
  "mcpServers": {
    "optics": {
      "command": "/absolute/path/to/.venv/bin/hksop",
      "args": ["mcp"]
    }
  }
}
```

## Run a design

Ask the agent to run a concrete acceptance test.

> Design a 399 nm fiber input at 100 mW with three fiber outputs delivering at least 20 mW each. Require independent power control, parallel output heads, 100 mm between the last two heads and a board no larger than 450 × 350 mm. Report losses, conflicts and missing evidence.

The same computation is reproducible without a model. In the activated environment, choose a fresh review directory.

```sh
hksop propose --example fiber --bundle review
hksop verify review
```

Open `logic.svg` for the optical graph. The proposal also includes the conceptual envelope `board.svg`, a candidate BOM, the input, calculation and replay manifest.

## From optical logic to a verified assembly

| Stage | Evidence |
| --- | --- |
| **01 · Optical logic** | A graph of the actual maps, ports and shared visits, with a working-point trace |
| **02 · Mounted plan** | A true top projection of attached kit STEP models on the specified breadboard, including grid, optical axes and propagation paths |
| **03 · 3D verification** | A named STEP assembly, offline 3D viewer and readback checks for solids, interference and obstructed beams |

Run the example from the repository root in the activated environment. The first command works without any CAD data.

```sh
hksop realize --example relay --through logic --bundle schematic
python -m pip install '.[cad]'
hksop attach-library /absolute/path/to/HKSOP-Library
hksop realize --example relay --bundle assembly
```

Open `assembly/index.html` for the ordered review. The [lens-pair fixture](plugins/hksop-optics/hksop/realization/relay.json) uses a specific revision of the `new-lens-filter` kit from a separately attached library. Missing evidence yields `unknown`. A violated check yields `fail`. Completed artifacts and reasons survive either outcome. See the [input contract and verification scope](plugins/hksop-optics/hksop/standards/realization.md). The lens pair is a verification case. A detected overlap in the retainer is reported even when both optical axes are perfectly aligned.

| Executable problem | What to inspect | Expected evidence |
| --- | --- | --- |
| [Fiber distribution](plugins/hksop-optics/hksop/examples/fiber.json) · `propose` | Power budget and independent controls | 26.67 mW per output, 20 mW total dumped, rank 3 |
| [Differential steering](plugins/hksop-optics/hksop/examples/steering.json) · `search` | Two agent-defined topologies | Reject the shared upstream mirror. A 4 µrad drive produces +8 and −8 µrad |
| [Locked mirror](plugins/hksop-optics/hksop/examples/drift.json) · `diagnose` | Failure after 230 mm of propagation | ±5 µrad mirror drift produces ±2.3 µm, exceeding a ±0.5 µm tolerance |
| [Double-pass AOM](plugins/hksop-optics/hksop/examples/double_pass.json) · `tune` | One shared RF driver, two diffraction events | Synthetic calibration supports every combination of +150 to +170 MHz and 10–40 mW with stable pointing |

**Read the scope.** The first example assumes ideal optics and unit coupling. At these settings each branch needs at least 75% output coupling to deliver 20 mW. Its nominal result passes while overall feasibility remains `unknown`. None of these calculations authorizes manufacture.

Run `hksop tune --example double_pass` to inspect `O.power` and `O.freqShift` under `mapping.fields`. The [derivation](plugins/hksop-optics/skills/optical-design/references/tuning.md) shows why peak power reaches 81 mW but only 49 mW is available across the whole sweep. The example uses an ideal relay and synthetic data.

## When does a mirror need to be two inches?

At every visit the **effective projected diameter must exceed 1.5 times the local 1/e² intensity diameter**. Layer propagates q, accounts for incidence and offset, then applies any tighter clipping limit. These are catalog results at 532 nm and 45° incidence.

| Spot diameter | Clipping limit per surface | Eligible selection |
| --- | --- | --- |
| 10 mm | Geometric rule only | BDM1-A · 1 inch |
| 10 mm | 0.1% | BDM2-A · 2 inches |
| 20 mm | Geometric rule only | BDM2-A · 2 inches |
| 20 mm | 0.1% | No proven match |

```sh
echo '{"kind":"mirror","wavelength_nm":532,"aperture":{"radius_mm":5,"incidence_deg":45,"max_loss":0.001}}' | hksop select
```

Use `size_optics` to intersect candidates across visits. Automatic stations in `realize` match complete mounts, bases and required adjusters. Search authorized grid moves, retrace and check STEP geometry. See the [input examples and engineering rule](plugins/hksop-optics/hksop/standards/engineering/aperture.md) for evidence requirements.

## Tool map

| Agent decision | MCP tools |
| --- | --- |
| Interview a new user and update preferences | `interview` · `feedback` |
| Rank eligible SKUs, inspect parts and screen mechanical presets | `recommend` · `components` · `adjustment` |
| Find a coarse datum, fine angle and mirror normal for a mechanical preset | [`adjustment_map`](plugins/hksop-optics/skills/optical-design/references/adjustments.md) |
| Find adjacent post holes and a reversible slide setting from port vectors | [`place_mirror`](plugins/hksop-optics/skills/optical-design/references/layout.md#find-a-post-position-from-port-vectors) |
| Describe a problem and look up available physics | `example` · `validate` · `query` |
| Find candidates, check a specific part and share an instance | `size_optics` · `select` · `check_part` · `bind` |
| Edit a graph without losing its constraints | `create` · `replace` · `merge` · `set_factors` · `rollback` |
| Select a packaged module from a matrix and check its board datums | [`module_layout`](docs/architecture.zh-CN.md) |
| Verify simultaneous alignment at all fiber receivers | [`coupling_audit`](plugins/hksop-optics/hksop/standards/engineering/coupling.md) |
| Joint coverage and bounded steering design | `joint` · `align` |
| Compare topologies and arrange components | `search` · `propose` · `layout` |
| Compute a working point, solve targets and diagnose errors | `compile` · `trace` · `solve` · `diagnose` |
| Infer RF tunability, verify joint ranges and recover stage settings | [`tune`](plugins/hksop-optics/skills/optical-design/references/tuning.md) |
| Draw the graph, realize the design and read files | `schematic` · `realize` · `read_artifact` |
| Inspect a large result or retrieve a drawing and parts list | `read_result` · `artifact` |

Run `hksop tools` for CLI schemas. MCP provides session-local result and file retrieval. It accepts JSON only and opens no network port. See the [agent workflow](plugins/hksop-optics/skills/optical-design/SKILL.md) for references and pagination.

### How does an agent try a new topology?

In [differential steering](plugins/hksop-optics/hksop/examples/steering.json), an unknown map `UserDifferential` takes input vector `I` to outputs `A` and `B`. Constraints require +8 and −8 µrad of deflection. The agent decomposes the map into 50 mm of free space and another unknown map, `UserPair`, then supplies two candidates.

- **Steer before splitting.** Both beams inherit the same deflection. They cannot meet opposite targets.
- **Split before steering.** Two mirrors turn in opposite directions. A single 4 µrad setting meets both targets.

Both topologies live in the request's `rules`. An agent can add a third candidate there and reuse the same constraints. Inspect the selected settings with the Python API.

```python
from hksop.tools import run

request = run("example", {"name": "steering"})
answer = run(**request)
assert answer["state"] == "pass"
print(answer["tried"][-1]["witness"])
```

## Library and standards

The [kit library](plugins/hksop-optics/skills/optical-design/references/kits.md) provides 21 optical poses and two mechanical records. Use `kit_map` for an HKSOP/0.7 graph and `support_map` for mounting faces. The VB6-F45 assembly uses two VB6-R4 brackets, a vertical board and a 45° mirror to turn +X into −Z.

```sh
echo '{"kind":"kit","wavelength_nm":null}' | hksop select
echo '{"sku":"LL-UMA1-N13"}' | hksop kit_map
echo '{"sku":"VB6-F45"}' | hksop kit_map
echo '{"sku":"VB6-R4"}' | hksop support_map
```

The [AI21 and L50 presets](plugins/hksop-optics/skills/optical-design/references/adjustments.md) are available offline. Try an absolute mechanical yaw of +22.5° on the 12.5 mm direct mount.

```sh
echo '{"kind":"adjustment","wavelength_nm":null}' | hksop select
echo '{"kind":"adjustment","wavelength_nm":null,"sku":"AI21-D-R1","filters":{"mount":"board"}}' | hksop check_part
echo '{"sku":"AI21-D-R1","requirements":{"axis":"yaw","value":22.5}}' | hksop adjustment_map
```

Two settings reach the same angle. M4-1 uses 0° + 22.5° and M4-2 uses 45° − 22.5°. Only M4-1 matches the registered STEP pose. All three R1 assemblies remain **blocked** for automatic placement. Inspect `withheld` in `adjustment` for the reasons.

The plugin includes the optical catalog. See the [engineering directory](https://github.com/ustcredapple-dotcom/HKSOP-Library/tree/main/engineering) for original custom parts, drawings, mounting interfaces, kit BOMs and product links. Use matching supplier originals for physical review. Teams can set priorities by use case. Personal preferences stay in the host account. Agents ask about trade-offs during the first one or two design conversations and capture later changes without reading past chats.

```sh
hksop audit-library ./candidate
hksop attach-library ./candidate
echo '{"type":"kit","kind":"mirror"}' | hksop components
echo '{"requirements":{"axis":"yaw","value":3.5,"mount":"post"}}' | hksop adjustment
```

Replace `./candidate` with your library directory or set `HKSOP_LIBRARY` to the absolute path of a verified library. Without it the optical catalog still works. Set `live: true` when the load must remain mounted. A scale division alone cannot establish positioning accuracy.

| Task | Reference (Chinese) |
| --- | --- |
| Add parts and validate assets and dependencies | [Library contract and runnable fixture](plugins/hksop-optics/hksop/standards/intake.md) |
| Interview users and handle corrections | [Preference lifecycle](plugins/hksop-optics/hksop/standards/preferences.md) |
| Size each optical entrance and replan | [Projected aperture and installed hardware](plugins/hksop-optics/hksop/standards/engineering/aperture.md) |
| Derive setup and run requirements | [Drift recovery, locking and programmed changes](plugins/hksop-optics/hksop/standards/engineering/operation.md) |
| Assign steering controls and budget PBS errors | [Joint fiber alignment](plugins/hksop-optics/hksop/standards/engineering/coupling.md) |
| Reconstruct assemblies and check travel | [Assembly and illustrated guides](plugins/hksop-optics/hksop/standards/engineering/assembly.md) |
| Specify dimensions, tolerances, threads and markings | [Engineering drawings](plugins/hksop-optics/hksop/standards/engineering/drawing.md) |
| Prepare and review manufacturing files | [Manufacturing package](plugins/hksop-optics/hksop/standards/engineering/manufacturing.md) |
| Assemble and check mounted kits | [Realization](plugins/hksop-optics/hksop/standards/realization.md) |

The nine guides are also MCP resources. Assembly verification is static. Drawing production, dynamic qualification and manufacturing sign-off remain separate.

## Architecture

Agents call the [MCP server](plugins/hksop-optics/hksop/mcp.py). The [CLI](plugins/hksop-optics/hksop/cli.py) and Python API share the same `tools.run` entry point for deterministic operations so a calculation can be replayed independently.

| Module | Responsibility | Allowed internal layers |
| --- | --- | --- |
| [`language`](https://github.com/ustcredapple-dotcom/HKSOP-Language) | External vectors, maps, units, constraints and generic solvers | None |
| [`library`](https://github.com/ustcredapple-dotcom/HKSOP-Library) | Physical models and part specifications | `language` |
| [`engine`](plugins/hksop-optics/hksop/engine) | Propagation, physical domains, alignment and error analysis | `language` · `library` |
| [`design`](plugins/hksop-optics/hksop/design) | Revisions, topology search and placement | `language` · `library` · `engine` |
| [`tools.py`](plugins/hksop-optics/hksop/tools.py) | Operation registry and input validation | `language` · `library` · `engine` · `design` · `drawing` |
| [`delivery.py`](plugins/hksop-optics/hksop/delivery.py) | Review files, integrity checks and replay | `language` · `library` · `engine` · `design` · `drawing` |
| [`preferences`](plugins/hksop-optics/hksop/preferences) | Interview state, rules and ranking | None |
| [`storage`](plugins/hksop-optics/hksop/storage) | Local profiles and asset verification | `language` · `library` · `preferences` |
| [`services.py`](plugins/hksop-optics/hksop/services.py) | Connect accounts and libraries outside deterministic replay | `tools` · `storage` · `preferences` · `library` · `language` |
| [`drawing`](plugins/hksop-optics/hksop/drawing) | Logic, projection, preview and offline review | `language` |
| [`cad`](plugins/hksop-optics/hksop/cad) | Open CASCADE geometry and STEP readback | — |
| [`realization`](plugins/hksop-optics/hksop/realization) | Ordered stages, station binding and evidence | `language` · `engine` · `library` · `storage` · `drawing` · `cad` |

The [plugin](plugins/hksop-optics) contains the Layer engine, manifest and skill. Compatibility imports preserve old Python paths. [Boundary tests](tests/test_boundaries.py) reject reverse dependencies. The two external packages are pinned in [pyproject.toml](pyproject.toml).

- [Language](https://github.com/ustcredapple-dotcom/HKSOP-Language/blob/main/docs/format.md) · HKSOP/0.7 vectors, mappings, constraints, shared factors and angular periods.
- [Models and catalog](plugins/hksop-optics/skills/optical-design/references/optics.md) · 86 LBTEK optical entries, three LBTEK mounts and three Kungshu mount proxies. Fan-out proposals use LBTEK optics and mounts by default. A legacy proxy must be named in `sku_order` and still needs fit and calibration checks.
- [Layout](plugins/hksop-optics/skills/optical-design/references/layout.md) · Board boundaries, ports, clearances, beam corridors, search budget and limits.

## Verification

```sh
python -B -m unittest discover -s tests -v
```

Exact solving covers bounded affine relationships and periodic equalities. Nonlinear models provide working points and local sensitivities. The agent supplies rewrite rules for unfamiliar topologies. If `search` reaches its budget limit, it returns `pass` when a verified candidate exists and `unknown` otherwise. A model that cannot decide a constraint leaves it unresolved. Two-dimensional checks leave 3D fit, real coupling and locked stability for engineering validation.

[License](LICENSE) · All rights reserved.
