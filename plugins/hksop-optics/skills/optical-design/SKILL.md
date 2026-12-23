---
name: optical-design
description: Design, diagnose and verify optical systems from inputs, output requirements and constraints using HKSOP. Use for beam splitting, steering, wave plates, polarization, Gaussian beams, coupling, LBTEK selection, optical tolerances bench layout, physical top views and STEP assembly verification.
---

# HKSOP optical design

You are the designer. The optics tools calculate a candidate under explicit assumptions. Use the user's language and units in the report.

## Learn how a new user works

Start each relevant conversation with `interview`, using a stable opaque `conversation_id` for this conversation. Never look up other chats. Ask one or two useful questions in the user's language, based on the first real design. Cover trade-offs, reusable hardware, procurement and scope. If the user declines, skip the interview and proceed. Do not create a profile for a user who asks you not to. For returning users, ask only the missing parts in the second conversation. Stop onboarding after one complete or two distinct conversations.

Call `feedback` with the current structured answers, a fresh `form_id` per decision and the observed `expected_revision`. Never include chat transcripts. Explicit lasting choices use `explicit`; isolated exceptions use `once`. After onboarding, reassess the profile at substitutions, rejected recommendations and changed priorities. Submit uncertain changes as `inferred` only, ask the targeted question and wait for an explicit answer before making it permanent. Revise or remove an outdated scoped preference using the same target and scope. Summarize the updated scope. See [preference rules](../../hksop/standards/preferences.md).

## Start with the boundary

When a local project supplies an output-only HKSOP intent and a fixture STEP, begin with [the integrated design workflow](../../../../docs/bench.zh-CN.md). Run `hksop bench outputs.hksop.json --frame frame.step --bundle review` using the two actual paths, then `hksop verify review`. Use the configured project launcher and attached Library. This workflow includes the whole-machine assembly, Creator receipts, readback and offline 3D. Inspect `review/index.html`, `review/view.html` and the unresolved conditions. If the automatic topology is unsuitable, preserve the original requirements and use the explicit workflow below.

Read [operating requirements](../../hksop/standards/engineering/operation.md) or `hksop://standards/engineering/operation` **before** choosing a topology. Derive independent functions from the measurement planes, frequencies, shot sequence and quantities that must stay fixed. Compare shared and independent paths. Do not infer fiber count from beam directions or independent absolute power from a ratio request.

Stop at the light delivered to the specified ports or region. Leave sample response to the experiment. If an experimental goal lacks an optical target, report achievable light and the missing specification. Distinguish sequential settings from simultaneous beams. State reference planes and denominators for optical efficiencies. Bound missing inputs when possible.

Separate changes of target from drift at a fixed target. Identify the reference plane, required hold time, opportunities to remeasure and whether manual access is acceptable. For precision alignment prefer remote recovery between runs, even with no scan. Use only the measured offsets, then hold one correction across all shots until the next permitted reset. Try locking each axis and solving jointly for the rest. Enforce required motors with `placement.motorized` for a module or `placement.stations.<id>.motorized` for a mounted station. Retain explicit hardware choices. Verify transitions against available time, actual disturbances against residual tolerances and return loads across settings. For polarization, name the incident states, required reachable set and locked tolerances. Select an implementation only after proving the required coverage. Trace the actual monitor plane and flag changes it cannot observe.

1. Identify input and output planes. Distinguish power at the coupler from power delivered into fiber. Record wavelength, power, polarization, required adjustability, mechanical limits and locked tolerances. Do not invent efficiencies or stability data. State assumptions explicitly when exploring.
2. Write an HKSOP/0.7 intent with one unresolved map. Keep the user's constraints on the parent. Call `validate` for syntax. See [vectors, mappings and constraints](https://github.com/ustcredapple-dotcom/HKSOP-Language/blob/main/docs/format.md).
3. Use `query` to find operations. Use `recommend` for eligible ranked optical SKUs. Compare `select` for unranked catalog data. Apply `check_part` before binding. Pass the ordered, deduplicated SKU choices to `propose` as `sku_order` so replay is independent of the current profile. Use LBTEK optics and mounts by default. Include a Kungshu proxy in `sku_order` only when explicitly requested, and retain its unverified status and reference link. Use `bind` to share one physical control across visits to a lens or mirror. See [optical models](references/optics.md).

## Use HKsop assemblies for board work

Read [the placement standard](../../hksop/standards/engineering/assembly.md) or `hksop://standards/engineering/assembly` before generating candidates. Use packaged HKsop stations by default. Resolve the physical kit ID, its mounting offsets, axis height, optical datum, rotation and envelope. Match the LBTEK optic to its actual slot. Recompute incidence, footprint and clearance from the installed rays. Require one eligible part across all settings and visits. Apply [layout](references/layout.md) with `placement.stations`. Inspect missing records, occupied holes, beam paths and angular travel. If the automatic family cannot fit, keep the nominal picture clearly marked and try a different registered placement. Never infer mounting from a sampling step or a part SKU.

For a physical design, follow [the assembly standard](../../hksop/standards/engineering/assembly.md). Local layouts send every gap to Creator automatically. For the whole instrument run `hksop assemble machine.json --bundle checked --render model` and `hksop verify checked --model model`. Include every physical station even if unbound. A separate CAD tool or repeated subassembly still needs the complete inventory, world coordinates and station reconciliation. Use [the assembly input](../../../../docs/assembly.zh-CN.md) and [adjustable stations](references/adjustments.md#return-adjustable-stations). Read each disposition. Include the returned STEP models at their registered transforms in a held review layer. Keep open jobs and unresolved interferences explicit.

## Independent receiver alignment

Read [the alignment standard](../../hksop/standards/engineering/coupling.md) or `hksop://standards/engineering/coupling`. For each receiving fiber, compare the relative beam and head coordinates `dx, dh, da, db`. Specify an alignment setting with nonzero light. Treat head placement and each reflective or large transmissive exit as fixed installation errors, with explicit common and exit-specific factors. Include both PBS T and PBS R. Thin plates require a budget too.

Reserve two separated two-axis mirrors per head after the last disturbing element. A pair before a split can serve at most one reference branch if all other branches have independent downstream compensation. Require equivalent joint evidence for alternatives. Use `coupling_audit` on the original graph and inspect `structure`, `coverage` and `missing`. Supply measured installation IDs only. Check lock noise at the same setting. Power rank, matching q and success at isolated heads cannot certify alignment.

For packaged components, read their validated module data via Library. Use `module_layout` for one fixed-orientation atomic module with named ports, a matrix or an unknown target, grid and envelope constraints. Use `realize` for the supported physical station workflows.

## Engineering evidence

- Query `components` for mechanical kits and their constituent parts. Compare compatible options for the specific use case, including alternatives. Check the actual record by ID, its blocked dependencies, interface, evidence and limitations. If no pack is attached, report this and keep the design provisional. The inventory is separate from the optical catalog. Consult [intake](../../hksop/standards/intake.md) before adding a part.
- For a horizontal single-mirror turn with a post-mounted translation, call [`place_mirror`](references/layout.md#find-a-post-position-from-port-vectors) directly with the port vectors and board limits. Let it try adjacent holes and supported reversed mounting before concluding a stroke is insufficient. Preserve explicit mounting locks. Record rejected trials and the signed world displacement separately from the scale reading.
- For a required preset, use `adjustment` with one mechanical axis and target at a time. Distinguish horizontal yaw, vertical pitch and linear translation. Verify mounting, travel, accessible locking, loaded height and whether live adjustment is required. Never combine independent screen results into a two-axis clearance claim. A hold cannot be bypassed by a ranking preference.
- For [AI21 yaw or L50 pitch](references/adjustments.md), look up `kind: "adjustment"` with `wavelength_nm: null` using `select` or `check_part`. Call `adjustment_map` with the absolute mechanical angle in degrees. If the user supplied a beam direction, first solve for the required mirror normal in the mounting frame. Report any post remount and check `step_pose_matches`. Keep blocked presets in `withheld`, even when `geometry_state` is `candidate`. Use `record_id` to inspect an attached assembly with `components`.
- Before mechanical handoff, read [assembly](../../hksop/standards/engineering/assembly.md), [drawing](../../hksop/standards/engineering/drawing.md) and [manufacturing](../../hksop/standards/engineering/manufacturing.md) for the relevant stage. These are also available as MCP resources under `hksop://standards/`. A schematic SVG or SHA-256 match cannot certify machining.

## Size every finite entrance

1. Read the [projected aperture rule](../../hksop/standards/engineering/aperture.md) or `hksop://standards/engineering/aperture`. Use local 1/e² intensity radii from propagated q or documented conservative radii. At each visit require the effective projected **diameter > 1.5 × the spot diameter**. Apply any stricter per-surface `max_loss` as a fraction. Record incidence from the normal and decenter allowance. Keep missing data unresolved.
2. Use `params.aperture` on the physical maps, `requirements.aperture` for fiber proposals and `size_optics` to intersect eligibility across shared visits. Pass `aperture` to `select`, `check_part` or `recommend`. Reject unsupported incidence angles and inadequate apertures before using preferences. Inspect `trace.aperture_state` separately from target satisfaction.
3. Use `placement.stations[ID].auto=true` to match complete kits including the installed mount, base and any required adjustment. Supply allowable poses and motion requirements. Let `placement.search` vary only authorized gaps and slides. Read each trial and the selected BOM. Re-evaluate after any optical, mechanical or distance change. Missing STEP registration, unsupported motion or exhausted search needs explicit follow-up before release.

## Design and iterate

- Call `example` with `name` set to `fiber`, `steering`, `drift` or `double_pass` to see a complete request. Replace example numbers and conditions with the user's actual requirements.
- For general topology, propose one or more subgraphs for each unresolved operation. Call `search` with the parent document and a dictionary of rules. Inspect rejected candidates and the joint witness. Add an alternative when the budget or a rule family is exhausted. A result is scoped to the supplied rules.
- For a passive fiber fan-out, `propose` can generate and compare candidates. Check `nominal`, `trials`, `power_rank`, `coupling`, `unresolved`, power balance, efficiency and geometry separately. For other graphs use `layout` with explicit envelopes and ports. Feed changed distances back into propagation parameters and recompute. See [engineering input](references/layout.md).
- For edits use `create`, then `replace`, `merge`, `set_factors` or `rollback` with `expected_rev`. Merge groups a boundary. Sharing a component requires a shared physical binding. Editing clears derived views.
- Pass the source document and chosen models to `compile`, `trace`, `solve` or `diagnose`. Trace evaluates one setting. Solve returns a common nominal setting for supported affine graphs. Write a proposed witness into control values and retest locked acceptance. Diagnose separates exact bounds from local derivatives. A full local rank alone does not prove controllability over a finite range.
- For RF control, use [tuning](references/tuning.md). Call `tune` on the complete optical graph. Read `mapping.fields` for the existing components, then check `joint`, `hold` and every stage. Never assume two visits to one device give independent controls. Never infer a sweep from a catalog carrier frequency.

For fixed optical assemblies, find a pose with `select` using kind `kit` and null wavelength. Use [kit_map](references/kits.md) for signed ports, mounting offsets and a traceable graph. Match its SKU and STEP digest when using the attached library. Use `support_map` for mechanical interfaces. For a horizontal beam turning downward, check VB6-F45 and its vertical-board mounting pattern. CT20 and CH-CLOSED terminate a path. Never infer clearance or manufacturing approval from an optical trace.

## Deliver an optical design in order

Use the [realization contract](../../hksop/standards/realization.md) for every physical design. Carry one graph forward. Present the stages in order even if one call returns them all. When a user requests only an intermediate stage, stop there.

1. **Logic first.** Show the actual topology with `schematic` or the proposal's `logic.svg`. Resolve unknowns, choose settings and give every physical gap a propagation map. Check the working point against the requested outputs.
2. **Mounted plan.** Use `components` to bind each physical station to a reviewed kit with matching interfaces. Set the board pattern and world-space input and output planes. Run `realize` through `plan` for a layout review, or let it continue to assembly. Present `02-board.svg` projected from the registered STEP models. Label `layout` and proposal `board.svg` as conceptual envelopes. They cannot satisfy this step.
3. **Assembly and verification.** Run `realize` through `assembly` and give the user the ordered `index.html`, offline viewer, STEP and check report. Confirm the revision, port residuals, hole matches, exemptions and all reported intersections. Include any adjustment hardware in the actual kit pose. With no registered pose or supported ray law, report the gap and keep the last valid stage. Do not flatten pitch, hide interference or substitute a drawing for a model.

After edits rerun from the same updated input. Stop on `fail` or `unknown`, explain the first blocking fact and keep the completed evidence. Preserve host-local artifact privacy. Do not publish kit geometry.

## Use results without copying graphs

MCP returns `result_id` with a result or summary. A top-level object argument may refer to the current session. For example, use `{"document":{"$result":"ID","pointer":"/design/document"}}` in `trace` after a proposal. For a search use `/selected/document`. For an example use `/request/document`. Paths are relative to the actual result. Pass model IDs and bindings again when needed.

Call `read_result` with the ID and a JSON Pointer such as `/design/views/parts/payload`. Follow `next_offset` with `offset` for pages. Use `artifact` with the proposal ID and `name` equal to `logic.svg`, `board.svg` or `bom.csv`. These calls return text. Save requested deliverables through the host's authorized file tools. IDs expire when the session ends or its cache evicts entries.

For `realize`, read `bundle_id` and `files` directly from the response. Call `read_artifact` with that ID, an exact filename and a byte offset. Decode each base64 chunk, follow `next_offset` and verify the file hash. For a large STEP use the local CLI with a new output directory when available.

## Report evidence

Separate modeled outputs, assumptions, violated constraints and unresolved checks. Give a numerical counterexample or conflicting constraint indices when available. Respect `conditional` and `unknown`. Distinguish missing model support from proven infeasibility. Do not infer calibrated performance, physical fit or manufacturing approval from a passing calculation or replay.
