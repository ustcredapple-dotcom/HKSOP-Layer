<div align="center">

# HKSOP-Layer

**Optical design tools for AI agents**

English · [简体中文](README.zh-CN.md)

[![Verify](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml/badge.svg)](https://github.com/ustcredapple-dotcom/HKSOP-Layer/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio-166963)](plugins/hksop-optics/mcp.json)

[Install](#install) · [Run a design](#run-a-design) · [Tool map](#tool-map) · [Library and standards](#library-and-standards) · [Architecture](#architecture) · [Verification](#verification)

</div>

Give an agent the input beam, target outputs and constraints. It proposes optical graphs. HKSOP computes their behavior, searches for shared settings, checks the layout and returns evidence the agent can use to revise the design.

![Ideal 399 nm fiber fan-out with three independent power controls](docs/optical-path.svg)

> **Why three controls?** Splitting 100 mW among three lossless outputs leaves two independent power ratios. To vary any output while holding the others fixed, the example adds adjustable attenuation and accounts for the rejected light. The local power Jacobian reaches rank 3.

## Install

Python 3.11+ is required. The plugin runs locally over standard input and output with no third-party runtime dependencies. The host supplies the AI model.

**Codex** · Add the marketplace and install its single plugin. Make sure `python3` on the host's PATH is version 3.11 or later.

```sh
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

Read `result.json` for the calculation, `board.svg` for the planar layout and `bom.csv` for candidate parts. The input and manifest travel with them. Verification checks hashes and re-executes the request.

| Executable problem | What to inspect | Expected evidence |
| --- | --- | --- |
| [Fiber distribution](plugins/hksop-optics/hksop/examples/fiber.json) · `propose` | Power budget and independent controls | 26.67 mW per output, 20 mW total dumped, rank 3 |
| [Differential steering](plugins/hksop-optics/hksop/examples/steering.json) · `search` | Two agent-defined topologies | Reject the shared upstream mirror. A 4 µrad drive produces +8 and −8 µrad |
| [Locked mirror](plugins/hksop-optics/hksop/examples/drift.json) · `diagnose` | Failure after 230 mm of propagation | ±5 µrad mirror drift produces ±2.3 µm, exceeding a ±0.5 µm tolerance |
| [Double-pass AOM](plugins/hksop-optics/hksop/examples/double_pass.json) · `tune` | One shared RF driver, two diffraction events | Synthetic calibration supports every combination of +150 to +170 MHz and 10–40 mW with stable pointing |

**Read the scope.** The first example assumes ideal optics and unit coupling. At these settings each branch needs at least 75% output coupling to deliver 20 mW. Its nominal result passes while overall feasibility remains `unknown`. None of these calculations authorizes manufacture.

Run `hksop tune --example double_pass` to inspect `O.power` and `O.freqShift` under `mapping.fields`. The [derivation](plugins/hksop-optics/skills/optical-design/references/tuning.md) shows why peak power reaches 81 mW but only 49 mW is available across the whole sweep. The example uses an ideal relay and synthetic data.

## Tool map

| Agent decision | MCP tools |
| --- | --- |
| Interview a new user and update preferences | `interview` · `feedback` |
| Rank eligible SKUs, inspect parts and screen mechanical presets | `recommend` · `components` · `adjustment` |
| Find adjacent post holes and a reversible slide setting from port vectors | [`place_mirror`](plugins/hksop-optics/skills/optical-design/references/layout.md#find-a-post-position-from-port-vectors) |
| Describe a problem and look up available physics | `example` · `validate` · `query` |
| Find candidates, check a specific part and share an instance | `select` · `check_part` · `bind` |
| Edit a graph without losing its constraints | `create` · `replace` · `merge` · `set_factors` · `rollback` |
| Compare topologies and arrange components | `search` · `propose` · `layout` |
| Compute a working point, solve targets and diagnose errors | `compile` · `trace` · `solve` · `diagnose` |
| Infer RF tunability, verify joint ranges and recover stage settings | [`tune`](plugins/hksop-optics/skills/optical-design/references/tuning.md) |
| Inspect a large result or retrieve a drawing and parts list | `read_result` · `artifact` |

Use `hksop tools` for the 19 reproducible operations and six local services. The last two tools operate on the MCP session cache. Tools accept JSON data only. MCP does not open a network port or accept filesystem paths. See the [agent workflow](plugins/hksop-optics/skills/optical-design/SKILL.md) for result references and pagination.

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

The plugin includes the optical catalog. Attach a separate library for STEP models, drawings, mounting interfaces and kit BOMs. Teams can set priorities by use case. Personal preferences stay in the host account. Agents ask about trade-offs during the first one or two design conversations and capture later changes without reading past chats.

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
| Reconstruct assemblies and check travel | [Assembly and illustrated guides](plugins/hksop-optics/hksop/standards/engineering/assembly.md) |
| Specify dimensions, tolerances, threads and markings | [Engineering drawings](plugins/hksop-optics/hksop/standards/engineering/drawing.md) |
| Prepare and review manufacturing files | [Manufacturing package](plugins/hksop-optics/hksop/standards/engineering/manufacturing.md) |

The same five guides are available through MCP `resources/list`. The plugin finds existing assets, checks hashes and screens mechanical options. CAD authoring, solid interference checks, drawing production and manufacturing sign-off remain separate engineering tasks.

## Architecture

Agents call the [MCP server](plugins/hksop-optics/hksop/mcp.py). The [CLI](plugins/hksop-optics/hksop/cli.py) and Python API share the same `tools.run` entry point for deterministic operations so a calculation can be replayed independently.

| Module | Responsibility | Allowed internal layers |
| --- | --- | --- |
| [`language`](plugins/hksop-optics/hksop/language) | Vectors, maps, units and constraints | None |
| [`library`](plugins/hksop-optics/hksop/library) | Physical models and part specifications | `language` |
| [`engine`](plugins/hksop-optics/hksop/engine) | Propagation, constraint solving and error analysis | `language` · `library` |
| [`design`](plugins/hksop-optics/hksop/design) | Revisions, topology search and placement | `language` · `library` · `engine` |
| [`tools.py`](plugins/hksop-optics/hksop/tools.py) | Operation registry and input validation | `language` · `library` · `engine` · `design` |
| [`delivery.py`](plugins/hksop-optics/hksop/delivery.py) | Review files, integrity checks and replay | `language` · `library` · `engine` · `design` |
| [`preferences`](plugins/hksop-optics/hksop/preferences) | Interview state, rules and ranking | None |
| [`storage`](plugins/hksop-optics/hksop/storage) | Local profiles and asset verification | `language` · `library` · `preferences` |
| [`services.py`](plugins/hksop-optics/hksop/services.py) | Connect accounts and libraries outside deterministic replay | `tools` · `storage` · `preferences` · `library` · `language` |

One [deployable package](plugins/hksop-optics) contains the manifest, skill and Python implementation. The [dependency tests](tests/test_boundaries.py) reject cycles and reverse imports. The language has no knowledge of brands, solvers or transports.

- [Language](plugins/hksop-optics/skills/optical-design/references/language.md) · HKSOP/0.7 vectors, mappings, constraints, shared factors and angular periods.
- [Models and catalog](plugins/hksop-optics/skills/optical-design/references/optics.md) · 85 LBTEK optical entries, three LBTEK mounts and three Kungshu mount proxies. Confirm actual fit and calibration.
- [Layout](plugins/hksop-optics/skills/optical-design/references/layout.md) · Board boundaries, ports, clearances, beam corridors, search budget and limits.

## Verification

```sh
python -B -m unittest discover -s tests -v
```

Exact solving covers bounded affine relationships and periodic equalities. Nonlinear models provide working points and local sensitivities. The agent supplies rewrite rules for unfamiliar topologies. If `search` reaches its budget limit, it returns `pass` when a verified candidate exists and `unknown` otherwise. A model that cannot decide a constraint leaves it unresolved. Two-dimensional checks leave 3D fit, real coupling and locked stability for engineering validation.

[License](LICENSE) · All rights reserved.
