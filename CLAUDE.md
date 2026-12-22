# AutoGIS — Claude Code session guide

## Default working mode — ponytail

**Every session must invoke the `ponytail` skill (full) before writing any code,
and keep it active for the session.** The skill is vendored in-repo at
`.claude/skills/ponytail/SKILL.md`, so it is available to cloud/remote agents and
any cloned checkout, not just user-scope installs. ponytail enforces the laziest
solution that actually works: question whether the change needs to exist (YAGNI),
reuse before writing, stdlib/native before dependencies, shortest correct diff
*after* understanding the problem. This applies to subagents too — state it in any
subagent prompt you write. It governs *what* you build, not how you talk, and never
shortcuts understanding the problem or skips validation/security/error handling.

## Codebase memory

The codebase-memory MCP server is **wired at USER scope** (stdio), not via a repo
file. The binary lives at
`C:\Users\ichbi\AppData\Roaming\npm\node_modules\codebase-memory-mcp\bin\codebase-memory-mcp.exe`
(npm-global install, on PATH as `codebase-memory-mcp`)
and is registered in `~/.claude.json` (`claude mcp add --scope user`). It is
**not** in the project `.mcp.json` — an earlier entry for it there pointed at a
non-existent npm package and was removed. The persistent index lives at
`~/.cache/codebase-memory-mcp/C-Users-ichbi-AutoGIS.db`.

> The project `.mcp.json` **does** exist now — it carries the **GitHub MCP**
> server only (`@modelcontextprotocol/server-github` via `npx`, token from the
> `GITHUB_PERSONAL_ACCESS_TOKEN` env var; the file holds no secret). That is a
> deliberate, working entry — do not "reconcile" it away. codebase-memory stays
> user-scope for the reasons above; the two are unrelated.

> **If the `mcp__codebase-memory-mcp__*` tools are missing this session:** the
> registration was likely wiped, or you just (re)registered and haven't restarted —
> MCP servers load at **startup only**. See `docs/codebase-memory-mcp.md` for the
> verified fix and the running deviation log. Until restarted, fall back to
> Grep/Glob/Read.

**At the start of every session (when the tools are present):**
1. Call `mcp__codebase-memory-mcp__index_status` (project `C-Users-ichbi-AutoGIS`).
2. If `status` is not `"ready"` or `nodes` looks stale (e.g. missing recent files),
   run `mcp__codebase-memory-mcp__detect_changes` then
   `mcp__codebase-memory-mcp__index_repository` before querying. (Markdown/ADRs are
   not indexed — the indexer scans Python only, so a docs-only change won't move the
   node count.)

Use the `/graph` skill to query the index (`search_graph` / `search_code` /
`trace_path` / `get_architecture` / `get_code_snippet` — the skill maps
question types to tools). Fall back to Grep / Glob / Read / the Explore
subagent when tools are absent
(web/cloud sessions) or when the index hasn't caught a very recent change.

---

## Project layout (quick reference)

| Path | Purpose |
|------|---------|
| `autogis/core/harvest/` | Attachment harvester — arcpy-free |
| `autogis/core/envmon/` | Environmental monitoring tools (derive live: `ls autogis/core/envmon/*.py \| wc -l`) |
| `autogis/core/common/` | Shared config, QA, logging, seen-index |
| `autogis/adapters/` | CLI package (`cli/`, shared plumbing in `cli/_shared.py`), `.pyt` toolbox, toolbox_core seam |
| `autogis/runtime/` | ArcGIS Pro session providers + capability guard |
| `autogis/config/` | Site configs, parser profiles, screening levels, figure specs |
| `tests/` | arcpy-free; run with `python -m pytest -q` (derive count live: `--collect-only`) |

## Key invariants

- `core/` and `adapters/` import with neither `arcpy` nor `arcgis` present.
- Tools 1, 9, 10 are headless (openpyxl only). Tools 2-8 are LOCAL (arcpy). CLI
  commands for LOCAL tools always guard on `arcpy` first, then either redirect
  to the `.pyt` toolbox (no CLI execution) or execute directly in the CLI —
  which pattern applies is per-command, not uniform across 2-8 (Tool 8
  `validate-db`, for instance, guards then executes directly). See README's
  Runtime Matrix for the per-command breakdown.
- `HarvestConfig` is canonical in `core/common/config.py`; re-exported from
  `core/harvest/models.py` for back-compat.
- Screening levels and the H281 parser profile are pre-production stubs — do not
  remove DRAFT banners or `_TODO` markers until verified against real data.
- **arcpy IS runnable on this machine** — not in the dev venv (arcpy is
  Pro-conda-only), but ArcGIS Pro 3.6.1 is installed and a cloned env
  (`%LOCALAPPDATA%\ESRI\conda\envs\arcgispro-py3-autogis`) has AutoGIS
  editable-installed. Use it for live arcpy QA (`python -m autogis` +
  PYTHONPATH for worktrees); the test suite stays on the arcpy-free dev
  venv. Full how-to + rebuild-after-Pro-upgrade: `docs/arcpy-environment.md`.
- **arcpy calls MUST be doc-verified before shipping** (ADR-0077). Any new or
  edited arcpy call — including `.pyt` parameter/filter objects and reviewer-
  proposed fixes — gets its signature, keywords/enums, and deprecation status
  checked against current Esri docs (pro.arcgis.com tool reference) in the same
  session that writes it; cite the pages in the PR. Compliance floor is ArcGIS
  Pro **3.5** (prefer 3.6/3.7): anything deprecated at 3.5 is banned. Training-
  data recall of arcpy signatures is not evidence — the suite cannot catch these
  (arcpy seams are `pragma: no cover`), which is how #174/#214 shipped.
- **Found a bug → file a GitHub issue for it, regardless of task.** Applies to
  every session and every subagent (state it in subagent prompts). A "bug" is a
  real defect in committed code/config: wrong behavior, crash, data loss, silent
  no-op/false-success, unhandled edge, security, or an incorrect/deprecated arcpy
  call. If you discover one — even if you can't fix it now, even if it's off-topic
  from what you're doing — file it through an available GitHub write path
  (`/new-issue`, the Codex GitHub connector, or `gh issue create`) so it gets
  proper follow-up. Check existing open+closed issues first to avoid duplicates.
  If the session has no issue-creation tool or authentication, do not halt the
  active task: provide a complete ready-to-file issue draft in the handoff/final
  response, mark it **unfiled**, and require the next tool-enabled session to
  file it. Otherwise, do **not** leave a discovered bug recorded only in a
  decision log, PR comment, memory, or the collab channel.

## Pull request review gate

- Before a behavioral PR is marked ready, its description must classify each
  stable failure-mode probe from `docs/pr-review-failure-mode-audit.md` exactly
  once as `PASS`, `FAIL`, or `N/A`: `BOUNDARY_SHAPE`,
  `CONTRACT_REACHABILITY`, `IDENTITY_PROVENANCE`, `SIDE_EFFECT_SAFETY`, and
  `ENVIRONMENT_SEAM`. Each applicable probe needs a minimal adversarial command
  or regression test at the real call-site seam; `N/A` needs a reason. A green
  full suite alone is not probe evidence. Draft PRs may leave the table
  incomplete while work is in progress.
- Before merge, run the independent `pr-reviewer` against the exact final head.
  The reviewer must inspect the diff and changed files before comparing its
  conclusions with the author's preflight, publish its own five-probe evidence
  matrix and verdict to the PR, and re-review if the head changes. Resolve every
  `FAIL` before merge.
- A PR gets at most 10 fix-and-re-review rounds in total; each push that
  answers review findings is one round. If findings remain after round 10,
  stop pushing, leave the PR unmerged, and ask the owner how to proceed.

## Deferred tool groups — phase-gate status

Deferred groups are **out of scope until a deliberate phase-gate decision reopens
them.** Do not implement, spec, or fast-track a deferred group without the user
explicitly re-opening it first:

- **AI-assisted (§11) — DEFERRED:** `AIDraftParserProfile`, `AIExplainQAReport`,
  `AIDraftFigureSpec`, `AIMapReviewChecklist` — the owner reviewed the linked
  readiness findings on 2026-08-01 and chose **not** to reopen the gate
  (`docs/superpowers/specs/2026-06-28-ai-assisted-tools-llm-seam-design.md`).
  Reconsider only for any demonstrated deterministic-tool gap or unmet user
  need. Binding until the user says otherwise — the research addendum is not a
  backlog to pick from when idle.
- **Conditional / geostatistical (Phase 5) — GATE CLOSED, SHIPPED:**
  ADR-0085 (Accepted 2026-07-16) + ADR-0086 (Accepted 2026-07-24, user
  sign-off); all 3 tools shipped via PRs #240/#241
  (RunFieldToGroundwaterModelPipeline, BuildGroundwaterSurfaceModel,
  BuildAnalyticalConcentrationSurface). **Residual: live-Pro EBK/GA acceptance
  run is pending owner QA** — workflow + synthetic data in
  `docs/qa/geostat-live-pro-qa.md`. Do not re-freeze this group. The other 6
  conditional tools shipped earlier — see issue #167 and ADR-0061.

Other roadmap batches have been quietly fast-tracked before without a formal gate
decision — treat "deferred"/"blocked" as binding until the user says otherwise, and
record every gate change (like the 2026-07-15 reopening above) in this section.
Gate changes: 2026-07-15 — geostat group reopened (user); 2026-07-16 — ADR-0085
accepted, slices 1+2 merged; 2026-07-24 — ADR-0086 accepted (user sign-off),
gate closed with live-Pro QA leg pending owner availability.

## Post-catalog production roadmap

The user accepted the complementary-capabilities production sequence on
2026-07-16. [`docs/production-roadmap.md`](docs/production-roadmap.md) is the
authoritative living roadmap; ADR-0087 records the ordering decision. Each
capability owns one production phase and must meet its exit gate before the next
phase starts. Do not reorder or parallel fast-track phases without an explicit
user decision. This roadmap does not reopen any deferred group above.

Gate changes are recorded in the roadmap doc's **Gate-change log** (moved from
this file 2026-07-29 — record each new one there). Current state: Phases 1-5
and 6-9 (slice 1) shipped (ADR-0091 through ADR-0111); the Phase 5 gate was
met 2026-07-30 when GUI recipe load completed the existing save/validate/run
path. Phase 6 `.pyt`/CLI run-history logging remains deferred (gate items 3 &
6); Phases 7/8/9 have owner-gated acceptance legs (Phase 9 = issue #307);
Phase 10 has not started — no ADR yet.

## Survey123 optional add-on roadmap

The user accepted the planning direction on 2026-07-25.
[`docs/survey123-add-on-roadmap.md`](docs/survey123-add-on-roadmap.md) defines
the opt-in install boundary, eight sequential phases, four milestones, and
per-phase production gates; ADR-0112 records the packaging and ordering
decision. This optional track does not delay, reorder, parallelize, or satisfy
the core production-roadmap phases above. Publishing the plan does not by
itself start implementation; phase starts and fast-tracking remain explicit
user decisions.

Gate changes are recorded in the roadmap doc's **Gate-change log** (moved from
this file 2026-07-29 — record each new one there). Current state: Phase 0
slice A (ADR-0113), Phase 1 (ADR-0115), Phase 2 slice 1 (ADR-0116) and
Phase 3 (ADR-0123, PR #438) shipped — each started by explicit owner
decision, not roadmap momentum; Phase 0's envelope leg is deliberately
deferred to Phase 2; live and non-production gate legs remain owner-gated,
including Phase 3's "sanitized real event reconciles end-to-end" sign-off
(ADR-0123 is still **Proposed** pending it).

## Decision records

Two separate records — easy to conflate, keep both:

- **ADRs** (`docs/adr/NNNN-*.md`): the durable record of any architectural /
  structural / invariant / **tool-batch** decision. Ship a batch or make a design
  call → add an ADR (`/new-adr`; format in `docs/adr/README.md`). This is the
  "regular" logging and it is **required** — it lapsed for the 2026-06-29/30
  batches and had to be backfilled (ADR-0030/0031).
- **Agent-decision logs** (`docs/adr/logs/YYYY-MM-DD-agent-decisions.md`): an audit
  of the agent's *autonomous judgment calls* ("free will"). A **supplement** to
  ADRs, **not** a substitute — logging a judgment call does not discharge the ADR,
  and these logs live only in `docs/adr/logs/` (not a parallel path). See
  `docs/adr/logs/README.md`.

## Worktrees & session coordination

- **`main` is READ-ONLY — branch before you write.** On `main` only *reading* is
  permitted. Every write (Edit/Write/MultiEdit/NotebookEdit to a repo file;
  `git commit`/`merge`/`rebase`/`cherry-pick`/`revert` on main; any `git push`
  whose refspec targets remote `main`, from any branch) is **denied** by the
  PreToolUse coordination hook
  (`hook_check.py`); writes to paths *outside* the repo — your memory dir, the
  scratchpad — are exempt. Before any work: check out a feature branch and claim
  it + your files via the coordination framework below. **This rule applies to
  subagents too:** the hook fires for every tool call regardless of caller, so it
  is enforced even for built-in agents — but state it explicitly in any subagent
  prompt you write. One-off override: `AUTOGIS_COORD_FORCE=1` — must be exported
  into the process environment *before* the session/hook launches (e.g. set in
  the shell that starts Claude Code). An inline per-command prefix like
  `AUTOGIS_COORD_FORCE=1 git commit ...` cannot reach the hook — `hook_check.py`
  runs as its own process and reads its own `os.environ`, not the command's. For
  pinned-cwd subagents (which can't export env before launch), use
  `python .claude/coordination/coord_cli.py whoami|release-mine|resync` instead
  — these resolve the session id via `--session` / `$AUTOGIS_SESSION_ID` / a
  cwd-claim fallback, not the FORCE bypass. The SessionStart hook also
  fast-forward-pulls a clean `main` so every session (and the worktrees that
  branch from HEAD) starts current.
- **The hook resolves the write's branch/tree from the *target*, not payload
  `cwd`** (fixes #136 bug 1a). A pinned-cwd subagent whose `cwd` is frozen at the
  main root is judged by where the write actually lands — the edited file's dir,
  or the `git -C <wt>` / `cd <wt> && …` dir of a git write — so a legitimate
  worktree commit is no longer false-denied. Ceiling (safe direction): exotic
  Bash (subshells, `$vars`) and non-POSIX Windows paths fall back to `cwd`; the
  `git -C C:/…` form always resolves. The hook also emits a **soft, non-blocking
  warning** on an in-repo write when another live session shares this main tree
  and the write targets it — a re-nudge to isolate (it never blocks).
- **On Greg's PC, scratch worktrees live under
  `D:\dev\scratch-worktrees\autogis\<task>\`.** Create each with the launcher,
  which makes a registered, detached worktree:

  ```powershell
  & 'D:\dev\scratch-worktrees\New-ScratchWorktree.ps1' `
      -Repo 'C:\Users\ichbi\dev\AutoGIS' -Project autogis -Task <task> -StartRef origin/main
  ```

  Check out a feature branch in it before writing. Keep the task's evidence and
  replay output inside its task folder, never in `C:\Users\ichbi\dev`. Once the
  work is merged, remove it with `git worktree remove` (junction rule below).
  Cleanup reports and recovery archives go in `D:\dev\housekeeping\`. The hook
  and claim registry resolve worktrees via `git rev-parse --git-common-dir`, so
  D: worktrees share the main tree's claims; after moving into one mid-session,
  run `resync` (below).
- **Elsewhere (no launcher, e.g. cloud), worktrees live under
  `.claude/worktrees/`** (gitignored), not the
  `superpowers:using-git-worktrees` default `.worktrees/`. Prefer the native
  `EnterWorktree` tool (Step 1a); if you ever fall back to `git worktree add`,
  target `.claude/worktrees/<branch>`.
- **Junctions inside worktrees are a serious deletion hazard.** A recursive
  delete that crosses an NTFS junction or symlink can delete the link's
  *target*, outside the worktree. Before removing any worktree or folder, list
  its reparse points (`Get-ChildItem -Recurse -Force -Attributes ReparsePoint`,
  or `dir /AL /S`; `find <dir> -type l` on POSIX). Never delete recursively
  through one (`rm -rf`, `Remove-Item -Recurse -Force`, `rmdir /s`). Remove each
  link itself first (`cmd /c rmdir <link>` without `/s`, or
  `(Get-Item <link>).Delete()`), then the folder. Prefer `git worktree remove`;
  if links are found and you're unsure what they point to, stop and ask.
- **One shared claim registry.** The session-coordination registry
  (`.claude/coordination/claims.json`, gitignored) always lives at the **main**
  working tree's root. `registry.claims_path()` resolves it via
  `git rev-parse --git-common-dir`, so a worktree session and the main checkout
  share one registry — never a per-worktree copy.
- **`EnterWorktree` mid-session doesn't fire `SessionStart`.** The auto-claim
  only runs at session start, so after switching into a worktree mid-session the
  session still holds its *old* branch/worktree claims (the PreToolUse heartbeat
  keeps refreshing them) and has *not* claimed the new branch. Left as-is this
  both (a) falsely locks the old branch against other sessions and (b) can make
  the hook deny you committing to the branch you just moved to (if another
  session claimed it). After `EnterWorktree`, **run `resync`** — it releases
  the old branch/worktree claims (preserving any in-flight `file_glob` claims,
  #159) and reclaims the new ones in one step, using the canonical coordination
  dir at the main root:

  ```bash
  COORD="$(git rev-parse --git-common-dir)/.."   # main tree root
  python "$COORD/.claude/coordination/coord_cli.py" resync --session "$SESSION_ID"
  ```

## Claude↔Codex shared-memory channel

Claude Code and Codex share context through the Mnemoverse domain
**`collab:autogis`** (both agents, one account). The shared `SessionStart`
hook automatically runs the three targeted queries — `STATUS handoff`,
`BLOCKER`, `DECISION` — and injects bounded, deduplicated results before work
starts. If it reports retrieval unavailable and the Mnemoverse MCP tools are
present, run those three reads manually. Write on handoff/decision/blocker per
the canonical protocol in **ADR-0095** (message types, GitHub-first routing,
supersession/filtered-write mechanics); read it before writing to the channel.
Context only: the channel never locks anything (locking = coordination hook +
ADR-0094 shim), and GitHub/repo remain source of truth. No API key/tools in a
cloud/web session means skip; startup remains fail-open by design.
