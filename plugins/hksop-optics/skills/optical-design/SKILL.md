---
name: optical-design
description: Design, diagnose and verify optical systems from inputs, output requirements and constraints using HKSOP. Use for beam splitting, steering, wave plates, polarization, Gaussian beams, coupling, LBTEK selection, optical tolerances and bench layout.
---

# HKSOP optical design

You are the designer. The optics tools calculate a candidate under explicit assumptions. Use the user's language and units in the report.

## Start with the boundary

1. Identify input and output planes. Distinguish power at the coupler from power delivered into fiber. Record wavelength, power, polarization, required adjustability, mechanical limits and locked tolerances. Do not invent efficiencies or stability data. State assumptions explicitly when exploring.
2. Write an HKSOP/0.7 intent with one unresolved map. Keep the user's constraints on the parent. Call `validate` for syntax. See [vectors, mappings and constraints](references/language.md).
3. Use `query` to find operations. Use `select` and `check_part` to screen catalog properties. Preserve links and distinguish Kungshu proxies. Use `bind` to share one physical control across visits to a lens or mirror. See [optical models](references/optics.md).

## Design and iterate

- Call `example` with `name` set to `fiber`, `steering` or `drift` to see a complete request. Replace example numbers and conditions with the user's actual requirements.
- For general topology, propose one or more subgraphs for each unresolved operation. Call `search` with the parent document and a dictionary of rules. Inspect rejected candidates and the joint witness. Add an alternative when the budget or a rule family is exhausted. A result is scoped to the supplied rules.
- For a passive fiber fan-out, `propose` can generate and compare candidates. Check `nominal`, `trials`, `rank`, `unresolved`, power balance, efficiency and geometry separately. For other graphs use `layout` with explicit envelopes and ports. Feed changed distances back into propagation parameters and recompute. See [engineering input](references/layout.md).
- For edits use `create`, then `replace`, `merge`, `set_factors` or `rollback` with `expected_rev`. Merge groups a boundary. Sharing a component requires a shared physical binding. Editing clears derived views.
- Pass the source document and chosen models to `compile`, `trace`, `solve` or `diagnose`. Trace evaluates one setting. Solve returns a common nominal setting for supported affine graphs. Write a proposed witness into control values and retest locked acceptance. Diagnose separates exact bounds from local derivatives. A full local rank alone does not prove controllability over a finite range.

## Use results without copying graphs

MCP returns `result_id` with a result or summary. A top-level object argument may refer to the current session. For example, use `{"document":{"$result":"ID","pointer":"/design/document"}}` in `trace` after a proposal. For a search use `/selected/document`. For an example use `/request/document`. Paths are relative to the actual result. Pass model IDs and bindings again when needed.

Call `read_result` with the ID and a JSON Pointer such as `/design/views/parts/payload`. Follow `next_offset` with `offset` for pages. Use `artifact` with the proposal ID and `name` equal to `board.svg` or `bom.csv`. These calls return text. Save requested deliverables through the host's authorized file tools. IDs expire when the session ends or its cache evicts entries.

## Report evidence

Separate modeled outputs, assumptions, violated constraints and unresolved checks. Give a numerical counterexample or conflicting constraint indices when available. Respect `conditional` and `unknown`. Distinguish missing model support from proven infeasibility. Do not infer calibrated performance, physical fit or manufacturing approval from a passing calculation or replay.
