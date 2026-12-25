# Reuse-first workflow

Start with the requirement. Run `wtk flow list --json` and `wtk find TEXT --intent --json`, then
`wtk describe FILE::Page --json` and `wtk find --automation-id ID --json` (or search by observed
name or type). These commands read source offline without importing project code. Reuse an existing
flow, intent or selector when it fits; zero new selectors is success.

For live evidence, run `wtk inspect --nodes --json --search TEXT`, or add `--objects` for the WPF
tree. Select a unique result's `ref`; run `wtk locate --ref REF --json` and
`wtk suggest --ref REF --json`. These import project pages and inspect the running app. Review
completeness, diagnostics, evidence and ownership. Repair broken roots first; otherwise extend the
owning component when needed. Add a page selector only as a last resort. A failed or partial lookup
never proves a selector is missing. Re-inspect after navigation, `wtk flow run`, or a stale ref.
Over MCP, a control is one line that ends with its reference (`ctl-…`); `get_control_properties` gives
the rest, and `detail: "full"` the whole document. When an answer says it was cut, narrow the search.
Use only references from the same server session; a WPF app (`backend: auto`) needs the
server started with `--allow-managed`. Before calling a control defined once, check `exclusions` in
`wtk duplicates --live --json`: a definition that could not be compared proves nothing.

Do not guess IDs, add sleeps or arbitrary indexes, weaken shared selectors, or duplicate windows.
Before changing a shared member, run `wtk usages FILE::Page.member --json` and review its callers and mounts. After editing run `wtk check FILE::Page.member --json` for the exact member, check all mounts and
run affected tests, `wtk lint --json` and `wtk duplicates --json`. MCP is optional; the guide explains installation and permissions. For a full example and command limits see the
[coding agents guide](https://github.com/MassimoNodin/wintestkit/blob/master/docs/guide/coding-agents.md).
