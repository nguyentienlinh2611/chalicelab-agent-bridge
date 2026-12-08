# Claude Code CLI in headless / programmatic mode (installed: 2.1.332)

Verified on 2026-12-08

Method: official docs fetched today as Markdown from `https://code.claude.com/docs/en/<page>.md` (the pages carry no date; they reference versions up to v2.1.337, and the changelog fetched today tops out at 2.1.339), plus read-only inspection of the installed binary (`claude --version` → `2.1.332 (Claude Code)`, `claude --help`, `claude <sub> --help`, and string search in `~/.local/share/claude/versions/2.1.332`). No prompt was sent to a model. Quotes are verbatim.

Confidence legend: **high** = quoted from an official page fetched today or observed on the installed binary; **medium** = official but indirect; **unverified** = could not confirm.

---

## 1. Print mode output: `json`, `stream-json`, fields, `--verbose`, exit codes

**Formats** (headless page, https://code.claude.com/docs/en/headless):

> `text` (default): plain text output · `json`: structured JSON with result, session ID, and metadata · `stream-json`: newline-delimited JSON for real-time streaming

`claude --help` (2.1.332): `"json" (single result), or "stream-json" (realtime streaming)`.

**`stream-json` requires `--verbose` in `-p` mode (observed in the binary, high):**

> `Error: When using --print, --output-format=stream-json requires --verbose`

(code: `if(D.outputFormat==="stream-json"&&!D.verbose){process.stderr.write(...)`). Every docs example also pairs them: `claude -p "Explain recursion" --output-format stream-json --verbose --include-partial-messages`.

**Result message** — the single object printed by `--output-format json` and the `type:"result"` line of `stream-json` (https://code.claude.com/docs/en/agent-sdk/typescript#sdkresultmessage):

```typescript
type SDKResultMessage =
  | { type: "result"; subtype: "success"; uuid; session_id: string;
      duration_ms: number; duration_api_ms: number; is_error: boolean;
      api_error_status?: number | null; num_turns: number; result: string;
      stop_reason: string | null; total_cost_usd: number; usage: NonNullableUsage;
      modelUsage: { [modelName: string]: ModelUsage };
      permission_denials: SDKPermissionDenial[]; structured_output?: unknown;
      terminal_reason?: TerminalReason; result_index?: number;
      credential_expires_at?: string; /* + timing fields */ }
  | { type: "result";
      subtype: "error_max_turns" | "error_during_execution"
             | "error_max_budget_usd" | "error_max_structured_output_retries";
      uuid; session_id; duration_ms; duration_api_ms; is_error: boolean;
      num_turns; stop_reason; total_cost_usd; usage; modelUsage;
      permission_denials: SDKPermissionDenial[]; errors: string[];
      startup_failure_reason?; terminal_reason?; result_index?; ... };
```

- `result` text exists only on `success`: "The `result` field holds the final text output and is only present on the `success` variant, so always check the subtype before reading it." (https://code.claude.com/docs/en/agent-sdk/agent-loop)
- `usage`: "main agent loop only. Excludes subagent and auxiliary model calls ... Prefer `modelUsage` for token/cost accounting."
- `total_cost_usd`: "cumulative estimated cost in USD ... A call that resumes a session also counts the totals restored from the session's earlier calls. It is an estimate, not a billing statement."
- `terminal_reason`: one of `"completed"`, `"max_turns"`, `"tool_deferred"`, `"aborted_streaming"`, `"aborted_tools"`, `"hook_stopped"`, `"stop_hook_prevented"`, `"background_requested"`, `"blocking_limit"`, `"rapid_refill_breaker"`, `"prompt_too_long"`, `"image_error"`, `"model_error"`, `"api_error"`, `"malformed_tool_use_exhausted"`, `"budget_exhausted"`, `"structured_output_retry_exhausted"`, `"tool_deferred_unavailable"`, `"turn_setup_failed"`.
- `credential_expires_at`: "the stored claude.ai login's latest expected end, as an ISO 8601 timestamp."
- `SDKPermissionDenial = { tool_name: string; tool_use_id: string; tool_input: Record<string, unknown>; auto_mode_unchecked?: ... }`. "`permission_denials` on the result message is the authoritative record."
- A success result can still have `is_error: true` semantics elsewhere: check both `subtype` and `is_error`. Startup failures give an `error_during_execution` result with "zeroed totals, and its `errors` array carries the failure message"; set `CLAUDE_CODE_STARTUP_FAILURE_RESULTS=1` to get such a result for every startup failure in `stream-json`.

**`system` / `init`** (first line of the stream unless plugin-install or SessionStart/Setup hook events precede it):

```typescript
type SDKSystemMessage = { type: "system"; subtype: "init"; uuid; session_id: string;
  agents?: string[]; apiKeySource; claude_code_version: string; cwd: string;
  tools: string[]; mcp_servers: { name: string; status: string; source?: string }[];
  model: string; permissionMode: PermissionMode; slash_commands: string[];
  output_style: string; skills: string[]; plugins: { name: string; path: string }[];
  plugin_errors?: [...]; capabilities?: string[]; ... };
```

Use it as a lock-down self-check: `tools`, `mcp_servers`, `skills`, `plugins`, `slash_commands`, `permissionMode` show what actually loaded.

**`assistant`**: `{ type:"assistant"; uuid; session_id; message: BetaMessage; parent_tool_use_id: string|null; error?; aborted?; ... }`. **`user`**: `{ type:"user"; message: MessageParam; parent_tool_use_id; tool_use_result?; isSynthetic?; ... }` (tool results come back as `user` messages). Subagent messages carry a non-null `parent_tool_use_id`.

Other `system` subtypes seen in the docs: `api_retry` (fields `attempt`, `max_retries`, `retry_delay_ms`, `error_status`, `error`), `permission_denied` (`tool_name`, `tool_use_id`, `message`), `plugin_install`, `compact_boundary`, hook events. The union has ~40 members: ignore unknown types/subtypes. "Find each `result` message by `type`, because a message such as a task notification can follow a result and start another turn."

`json` + `--verbose`: the binary keeps a separate flag (`outputFormat==="json"&&verbose`) and an accumulator array, which matches the long-standing behaviour of printing all messages as an array. Not documented today → **medium**; do not pass `--verbose` with `json`.

**Exit codes** (headless page):

> Claude Code exits with code 0 on success and a non-zero code when the run fails ... If you pass an invalid flag, Claude Code reports the error to stderr before the run starts. When a failure happens inside the run, such as missing authentication, Claude Code prints the failure as the result on stdout.

> If you stop a `claude -p` run with SIGTERM ... Claude Code exits with code 143. Claude Code leaves the turn that was in progress unfinished and records no result for it. To end the turn instead, send SIGINT ...

Startup failures documented as exit 1: resume of an unknown ID (`No conversation found with session ID: <session-id>`), invalid `--json-schema`, unparseable `~/.claude.json`, deleted cwd, `--settings` file > 2 MiB, missing `--permission-prompt-tool` tool. The exact code for `error_max_turns` / `error_max_budget_usd` is not stated in the docs (binary has an `is_error?1:0` exit path, medium).

Other output facts: piped stdin is capped at 10 MB; "If your program reads the stream slowly, Claude Code waits up to 30 seconds for queued output to drain before exiting."

Confidence: **high** (shapes, `--verbose`, 0/143); **medium** (exit code on limit errors, json+verbose array).

---

## 2. Session management

**Flags** (`claude --help` 2.1.332 and https://code.claude.com/docs/en/cli-reference):

- `--session-id <uuid>`: "Use a specific session ID for the conversation (must be a valid UUID)". Binary messages: `Error: Invalid session ID. Must be a valid UUID.`, `Session ID ${u} is already in use.`, `Error: --session-id with --continue or --resume also needs --fork-session.`
- `-r, --resume [value]`: by session ID, name, or "the absolute path to a session's `.jsonl` transcript file".
- `-c, --continue`: most recent conversation in the current directory. "`claude -p --continue` includes `-p`, SDK, and `/loop` sessions."
- `--fork-session`: "When resuming, create a new session ID instead of reusing the original".
- `--no-session-persistence`: "Disable session persistence so sessions are not saved to disk and cannot be resumed. Print mode only. The `CLAUDE_CODE_SKIP_PROMPT_HISTORY` environment variable does the same in any mode".

**Storage** (https://code.claude.com/docs/en/sessions#where-transcripts-are-stored):

> By default, Claude Code stores transcripts as JSONL at `~/.claude/projects/<project>/<session-id>.jsonl`, where `<project>` is your working directory path with non-alphanumeric characters replaced by `-`.

> The entry format is internal to Claude Code and changes between versions, so scripts that parse these files directly can break on any release.

`CLAUDE_CONFIG_DIR` moves everything: "If you set `CLAUDE_CONFIG_DIR`, every `~/.claude` path on this page lives under that directory instead. The same applies to `.claude.json`, which otherwise sits at `~/.claude.json`." (https://code.claude.com/docs/en/claude-directory). Credentials move too: "If you've set the `CLAUDE_CONFIG_DIR` environment variable, Claude Code keeps the `.credentials.json` file under that directory instead" (https://code.claude.com/docs/en/authentication#credential-management) — a fresh per-conversation config dir is therefore **not logged in**.

`CLAUDE_CODE_PROJECT_DIR_NAME` (v2.1.234+) is made for exactly this host pattern: "This suits a host that embeds Claude Code and gives each session its own config directory." Example: `CLAUDE_CONFIG_DIR=/srv/tenant-a CLAUDE_CODE_PROJECT_DIR_NAME=work claude` → transcripts in `/srv/tenant-a/projects/work/`. Must be 1–64 letters/digits/hyphens/underscores, read only from the launching environment, ignored without `CLAUDE_CONFIG_DIR`.

**Does resume-by-ID depend on the working directory?** No, since v2.1.223:

> You can run `claude --resume <session-id>` from any directory ... Claude Code looks for the ID in this order: 1. The current project directory and its git worktrees 2. Every other project on this machine. The cross-project search resolves the ID only when exactly one other project holds a transcript with messages for it, so a hand-copied duplicate makes Claude Code report not-found rather than resume an arbitrary copy.

"On this machine" means under the active config dir; a session is invisible from another `CLAUDE_CONFIG_DIR`. `--continue` *is* directory-bound.

**What resume does not restore** — pass again every time: `--mcp-config`, `--plugin-dir`, `--add-dir`, `--settings`, `--fallback-model`, `--tools`, `--allowedTools`, `--disallowedTools` ("pass flags such as these again, because Claude Code doesn't restore them"). Permission mode in `-p --resume`: "Claude Code starts the run in the permission mode a new `claude -p` run would start in". The system prompt is the opposite: it is recorded on the first request and reused ("every later request uses that recorded prompt, including after you return to the conversation with `--resume` or `--continue`") until compaction, unless `--system-prompt-snapshot off`.

**Retention** (https://code.claude.com/docs/en/claude-directory#cleaned-up-automatically, https://code.claude.com/docs/en/settings-reference#cleanupperioddays):

> Claude Code deletes the files in the paths below once they're older than `cleanupPeriodDays` ... The default is 30 days and the minimum is 1; setting `0` fails with a validation error.

The sweep runs "as a background sweep after a session starts". `CLAUDE_CODE_TRANSCRIPT_LOCAL_GC=1` (v2.1.287+) trims a long `-p` transcript after compaction once over 5 MB. `claude purge [path]` deletes a project's local data.

**Same session resumed by two processes** (sessions page):

> If you resume the same session in two terminals or two `claude -p` runs at the same time, both write to one transcript. When you resume that session later, messages from one of them can be missing. To keep both conversations, add `--fork-session` to each `claude` command.

There is no lock for plain `-p` runs; the bridge must serialize per session. (`Session ID … is already in use` exists for `--session-id`; its exact trigger was not tested.)

**Interrupted turns**: after SIGTERM, "When you resume the session, Claude Code leaves the interrupted turn as it is, and your next prompt drives the conversation." `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1` continues it instead.

Confidence: **high**.

---

## 3. Limits: `--max-turns`, `--max-budget-usd`, wall-clock

**`--max-turns` is still supported in 2.1.332; it is only hidden from `--help`.** Binary: `new Gs("--max-turns <turns>","Stop after this many turns (only works with --print)").argParser(ro).hideHelp()`. Docs (cli-reference): "`claude --help` does not list every flag, so a flag's absence from `--help` does not mean it is unavailable." and

> `--max-turns` | Limit the number of agentic turns (print mode only). No limit by default.

Also `CLAUDE_CODE_MAX_TURNS`: "Cap the number of agentic turns when no explicit limit is passed. Equivalent to passing `--max-turns`, which takes precedence when both are set." Counting: "Count each turn with tool calls, plus one for the final text-only response. Without that extra turn, the run ends with a `ResultMessage` of subtype `error_max_turns` and no final response." (agent-loop page)

**`--max-budget-usd`** (cli-reference):

> Stop the run once estimated spend on API calls reaches this amount (print mode only). Claude Code checks the cap against its client-side cost estimate, which can differ from your bill. Spend from subagents counts toward the cap. Spend can pass the cap, so leave headroom. When you return to a conversation with `--continue` or `--resume`, totals restored from earlier runs don't count toward it.

So the cap is **per process run**, while `total_cost_usd` on a resumed run is the **whole session's** total (since v2.1.277: "Read the latest result for the session total; summing results double-counts the restored spend"). On a Max subscription the dollar figure is a list-price estimate, not money charged: "The `total_cost_usd` and `costUSD` fields are client-side estimates ... computed ... from a price table bundled at build time". Reaching the cap → result subtype `error_max_budget_usd`.

**Built-in wall-clock timeout for a whole `-p` run: none found.** What exists is per-part:

- `API_TIMEOUT_MS`: header wait per API attempt, default 600000; stream idle watchdogs 180–300 s.
- `BASH_DEFAULT_TIMEOUT_MS` 120000, `BASH_MAX_TIMEOUT_MS` 600000 (a timed-out command may move to the background).
- After the last turn: "Claude Code stops whatever is still running after 10 minutes of continuous idle waiting by default" (`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`; a background command started by the main conversation is exempt).
- `MCP_TIMEOUT` 30 s startup.

The bridge must enforce its own deadline (SIGINT, then SIGTERM → exit 143, no result line).

Confidence: **high** (flags, budget semantics); **medium** for "no global timeout" (absence of evidence across env-vars, headless and cli-reference pages).

---

## 4. Permission modes and prompts in `-p`

`--permission-mode` choices in 2.1.332 help: `"acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"`. `manual` is an alias for `default` (v2.1.200+).

Table (https://code.claude.com/docs/en/permission-modes#available-modes), "What runs without asking":

| Mode | Verbatim |
| :- | :- |
| `default` (Manual) | "File reads inside your working directories and other actions that need no approval, such as starting a subagent" |
| `acceptEdits` | "Reads, file edits, and common filesystem commands (`mkdir`, `touch`, `mv`, `cp`, etc.)" — detail: `mkdir`, `touch`, `rm`, `rmdir`, `mv`, `cp`, `sed`, only inside the working directories |
| `plan` | "Reads, plus classifier-approved commands when auto mode is available" |
| `auto` | "Everything, with background safety checks" |
| `dontAsk` | "File reads inside your working directories and pre-approved tools; anything that would prompt is denied, though a mod you installed can still approve some of those calls" |
| `bypassPermissions` | "Everything" |

"Deny rules block in every mode, including `bypassPermissions`. ... Allow rules have no effect in `bypassPermissions`."

**Starting mode of `-p`**: "In Claude Code v2.1.302 or later, `claude -p` and Agent SDK runs with no permission mode set start in Manual mode. ... Calls needing approval are denied unless you approve them with an allow rule, hook, `canUseTool` callback, or `--permission-prompt-tool`." Order of sources: `--permission-mode` flag → `permissions.defaultMode` in a settings file → built-in default. A project file cannot set `auto` or `bypassPermissions` ("the value doesn't take effect"), but it **can** set `acceptEdits`, `plan` or `dontAsk` if project settings load.

**What happens in `-p` when a call would need a prompt** (headless page): "In a Manual mode `claude -p` run, a call that needs approval is denied unless something approves it, such as a `PermissionRequest` hook or a `--permission-prompt-tool`." The run continues; the denial is a tool error for the model, a `system/permission_denied` event, and an entry in `permission_denials`.

**`dontAsk`**: "Claude Code auto-denies every tool call that would otherwise prompt you". Still runs: reads in working dirs, the read-only Bash set, anything covered by `permissions.allow` / `--allowedTools` or a `PreToolUse` hook allow. Always denied even with an allow rule: `ask` rules, `AskUserQuestion`, org-`ask` connector tools, MCP tools marked `requiresUserInteraction`. Protected-path writes (`.git`, `.claude`, `.mcp.json`, shell rc files, …) are **Denied** in `dontAsk`, "Prompted" in default/acceptEdits (→ denied in bare `-p`), classifier-decided in `auto`, **Allowed** in `bypassPermissions`. Documented CI recipe: `claude -p "run the test suite" --permission-mode dontAsk --allowedTools "Bash(npm test)" "Read"`.

**`plan`**: "Claude reads files, runs shell commands to explore, and writes a plan, but does not edit your source." "Plan mode keeps its blocks wherever Claude Code runs without an interactive terminal, including non-interactive runs with `-p`". Shell commands during planning: with auto mode available and `useAutoModeDuringPlan` on (default) "the classifier reviews shell commands"; otherwise non-read-only commands prompt (→ denied in bare `-p`). Edits go to the permission host; in a bare `-p` run there is none, so they are denied. Nothing can approve the plan without a `--permission-prompt-tool`/SDK host, so `-p --permission-mode plan` yields a plan as text and stops. `-p --resume` re-enters plan mode only with a `--permission-prompt-tool` and no `--permission-mode`.

**`auto`**: classifier model reviews actions. Available on "All plans", models "Claude Opus 4.6 or later, Sonnet 4.6 or later, Haiku 5.5, or a Fable model"; falls back to Manual if unavailable. In `-p`: "When repeated blocks reach a threshold, the action doesn't run and Claude keeps working. Claude Code doesn't stop the run." Warning in docs: "Auto mode reduces permission prompts but does not guarantee safety."

**`bypassPermissions`**: "disables permission prompts and safety checks so tool calls execute immediately, including writes to protected paths." "Only use this mode in isolated environments like containers, VMs, or dev containers without internet access". Refused as root, refused under `--restricted`. "In non-interactive mode no dialog is shown."

**`--permission-prompts <host|none>`** (v2.1.259+; help text): `"host" (the SDK host or --permission-prompt-tool) or "none" (nobody: anything that would prompt is denied automatically; the permission mode still decides everything else)`. With `none`: "Anything that would prompt is denied unless a `PermissionRequest` hook allows it, Claude is told that nobody can approve the request and not to retry it, and the run continues." It also "removes the tools that need an answer from a person, such as `AskUserQuestion`". Persistent equivalent: `permissions.denyInsteadOfPrompting: true` (v2.1.319+; "User or managed, and `--settings`. A repository can't set it for you.").

**`--permission-prompt-tool <mcp tool>`** (hidden flag, present in 2.1.332): "Specify an MCP tool to handle permission prompts in non-interactive mode. Pass the full name, such as `mcp__<server>__<tool>`". The tool must return one text block whose text is `{"behavior": "allow"}` or `{"behavior": "deny", "message": "<reason>"}` (optional `updatedInput`), and no `structuredContent` (FastMCP: `structured_output=False`). If the tool is not connected, the run "exits with this error, and exit code 1, on the first tool call". With a prompt tool set, `permission_denied` stream events are not emitted.

Confidence: **high**.

---

## 5. Tool lock-down flags and permission-rule syntax

**Three different levers** (cli-reference):

- `--tools`: "Restrict which built-in tools Claude can use. Use `\"\"` to disable all, `\"default\"` for the default set, or tool names like `\"Bash,Edit,Read\"`. ... The flag doesn't affect MCP tools; to deny those too, use `--disallowedTools \"mcp__*\"`." (Default set on Linux leaves out `Glob` and `Grep`.)
- `--allowedTools`: "Tools that execute without prompting for permission ... To restrict which tools are available, use `--tools` instead." It is an allow *rule* list, not an availability list: "Calls to tools you didn't list run if they need no approval."
- `--disallowedTools`: "Deny rules. A bare tool name removes the matching tools from Claude's context: `\"Edit\"` removes Edit, `\"*\"` removes every tool, and `\"mcp__*\"` removes every MCP tool. A scoped rule such as `Bash(rm *)` leaves the tool available and denies only calls that match as written".

**Rule evaluation** (https://code.claude.com/docs/en/permissions): "Rules are evaluated in order: deny, then ask, then allow. The first match in that order determines the outcome, and rule specificity doesn't change the order." "If a tool is denied at any level, no other level can allow it." "Permission rules are enforced by Claude Code, not by the model."

**Bash**: `Bash(npm run build)` exact; `Bash(npm run *)` prefix; "`Bash(ls *)` requires a space after `ls`, so `lsof` doesn't match"; `:*` suffix equals a trailing ` *`. Compound commands are split on `&&`, `||`, `;`, `|`, `|&`, `&`, newlines and "Every subcommand must be allowed". Limits, verbatim: "a deny or ask rule covers the invocation Claude usually produces and isn't a security boundary around the program" (`Bash(curl *)` does not stop `/usr/bin/curl …` or `sh -c 'curl …'`). "For filesystem and network enforcement that doesn't depend on the command text, use sandboxing."

**Read / Edit paths** (gitignore syntax, four anchors):

| Pattern | Meaning |
| - | - |
| `//path` | "Absolute path from filesystem root" — `Read(//Users/alice/secrets/**)` |
| `~/path` | "Path from home directory" |
| `/path` | "Path relative to the settings source"; for CLI flags: `<primary working directory>/path` |
| `path` or `./path` | "Path relative to current directory" |

> A pattern like `/Users/alice/file` isn't an absolute path. The single leading slash anchors at the settings source, not the filesystem root. Use `//Users/alice/file` for absolute paths.

`Edit` rules cover all file-editing tools; `Write(path)`, `Glob(path)`, `Grep(path)` rules "don't match" (use `Edit(...)` / `Read(...)`). Read/Edit deny rules are best-effort for Bash: "A subprocess that reads or writes files indirectly, like a Python or Node script that opens files itself" is not covered. Hard block for file tools: `permissions.blockReadsOutsideWorkingDirectories` / `permissions.blockWritesOutsideWorkingDirectories` (v2.1.314+; "The key doesn't limit shell commands, MCP tools, or the programs hooks run").

**WebFetch**: `WebFetch(domain:example.com)` (exact host), `WebFetch(domain:*.example.com)` (subdomains, not the apex), `WebFetch(domain:*)`; bare `WebFetch` in deny removes the tool.

**MCP**: `mcp__<server>` or `mcp__<server>__*` (all tools of a server), `mcp__<server>__<tool>`. "Allow rules accept tool-name globs only after a literal `mcp__<server>__` prefix ... An unanchored allow glob such as `\"*\"`, `\"B*\"`, or `\"mcp__*\"` is skipped and doesn't auto-approve anything." Deny accepts `mcp__*`.

**Newer flags**

- `--restricted` — added in **2.1.248**. Changelog: "Added `--restricted` (or `CLAUDE_CODE_RESTRICTED=1`): removes the built-in tools that run commands or code and `WebFetch` (unless named in `--tools`), keeps file tools inside the working directory, refuses `bypassPermissions`, and ignores user, project and local settings files". Docs row: "Restricted mode for evaluation harnesses: removes WebFetch and built-in tools that run commands or code. Hooks, plugins, and MCP servers you pass with flags can still run commands. To keep a removed tool, name it individually in `--tools`. Confines built-in file tools to the working directories and some of Claude Code's own files, loads only managed settings and `--settings`, and refuses `bypassPermissions` and new cloud sessions. Requires v2.1.248 or later". 2.1.332 help adds: "add --strict-mcp-config to skip MCP servers too ... lets only a person or the configured permission handler approve writes to settings, git and tool-configuration files." `CLAUDE_CODE_RESTRICTED` is ignored in a settings `env` block.
- `--safe-mode` — added in **2.1.169**. Changelog: "Added `--safe-mode` flag (and `CLAUDE_CODE_SAFE_MODE`) to start Claude Code with all customizations (CLAUDE.md, plugins, skills, hooks, MCP servers) disabled for troubleshooting". Docs: "Authentication, model selection, built-in tools, and permissions work normally, which differs from `--bare`." Disabled list (debug-your-config page): CLAUDE.md; skills, plugins, hooks; MCP servers; custom commands and agents; output styles; keybindings; auto memory, workflows, themes, LSP servers; status line. Managed policy and managed hooks stay on. It is a troubleshooting switch that keeps OAuth working — the only "everything off" switch that does.
- `--bare`: "skip auto-discovery of your hooks and of skills, custom commands, subagents, MCP servers, auto memory, and CLAUDE.md". But: "In bare mode, Claude Code never reads OAuth credentials or the system keychain." and "Bare mode does not read `CLAUDE_CODE_OAUTH_TOKEN`." → **unusable with a Max subscription.** Also: "`--bare` ... will become the default for `-p` in a future release." Note it still "reads settings files and their permission rules", and "The project's `env` block and helpers such as `awsAuthRefresh` in its settings files still apply".
- `--setting-sources <sources>`: "Comma-separated list of setting sources to load (user, project, local)." Binary: an empty string parses to `[]` (no sources); unknown names throw `Invalid setting source`. What each source carries is in section 7.
- `--settings <file-or-json>`: "Values you set here override the same keys in your `settings.json` files for this session, but most lists merge with theirs." Precedence: "managed settings, command line, project local, shared project, user." File ≤ 2 MiB. `/path` rules in it anchor at "`<directory of file>/path`".
- `--strict-mcp-config`: "Skip the MCP servers configured in places such as `.mcp.json`, `~/.claude.json`, or a plugin, and load the ones you pass with `--mcp-config`." Also the documented way to suppress claude.ai connectors.
- `--disable-slash-commands`: "Disable all skills and commands for this session".
- `--system-prompt` "Replaces the entire default prompt" ("Replacing drops all of the default prompt, including tool guidance and safety instructions"; also drops the git status snapshot) vs `--append-system-prompt` "Appends to the default prompt". Both have `-file` forms (hidden in help) and can be combined.
- `--system-prompt-snapshot <on|off>` (v2.1.257+): default `on` = prompt recorded on the first request and reused on every resume until compaction; `off` rebuilds each request. Under `--bare` recording is off by default.

Confidence: **high**.

---

## 6. Environment variables and network hosts

From https://code.claude.com/docs/en/env-vars (verbatim fragments):

| Variable | Fact |
| - | - |
| `CLAUDE_CONFIG_DIR` | "Override the configuration directory (default: `~/.claude`). All settings, session history, and plugins are stored under this path." Ignored in project and local settings. |
| `CLAUDE_CODE_OAUTH_TOKEN` | "OAuth access token for claude.ai authentication. Alternative to `/login` for SDK and automated environments. ... Takes precedence over keychain-stored credentials. Generate one with `claude setup-token`." One-year token; "It can't establish Remote Control sessions or fetch claude.ai connectors." Carries only the `user:inference` scope. |
| `ANTHROPIC_API_KEY` | "When set, this key is used instead of your Claude Pro, Max, Ultra, Team, or Enterprise subscription even if you are logged in. In non-interactive mode (`-p`), the key is always used when present." → must be **unset** in the child env or runs bill the API. |
| `ENABLE_CLAUDEAI_MCP_SERVERS` | "Set to `false` to stop Claude Code from fetching claude.ai MCP servers. Enabled by default for logged-in users." Setting: `disableClaudeAiConnectors`. |
| `DISABLE_AUTOUPDATER` | "Set to `1` to disable automatic background updates." (`DISABLE_UPDATES` blocks manual ones too.) |
| `DISABLE_TELEMETRY` | "Set to any non-empty value ... Setting it to `0` or `false` still opts out ... Also disables feature-flag fetching." |
| `DISABLE_ERROR_REPORTING` | same any-non-empty rule; does not disable feature flags. |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | disables "auto-updates, telemetry, error reporting, the `/feedback` command, ... release notes, ... and availability checks"; "Also disables feature-flag fetching". |
| `CLAUDE_CODE_DISABLE_AUTO_MEMORY` | "Set to `1` to disable auto memory. ... When disabled, Claude does not create or load auto memory files". Setting: `autoMemoryEnabled: false`. |
| `CLAUDE_CODE_DISABLE_CLAUDE_MDS` | "Set to `1` to prevent loading any CLAUDE.md memory files into context, including user, project, and auto memory files". |
| `HTTPS_PROXY` / `HTTP_PROXY` / `NO_PROXY` | standard; first set of `https_proxy`, `HTTPS_PROXY`, `http_proxy`, `HTTP_PROXY`. "Claude Code does not support SOCKS proxies." |
| `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` | "Set to `1` to strip credentials from the environments of the subprocesses Claude Code starts, such as Bash commands, hooks, and stdio MCP servers." Removes `CLAUDE_CONFIG_DIR` too; "On Linux, the scrub also runs Bash subprocesses in an isolated PID namespace". |
| `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS`, `CLAUDE_CODE_DISABLE_AGENT_VIEW`, `CLAUDE_CODE_DISABLE_CRON`, `CLAUDE_CODE_DISABLE_TERMINAL_TITLE` | turn off background Bash/subagents, background sessions, `/loop`/cron, and the small-model title request. |
| `CLAUDE_CODE_MAX_TURNS`, `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`, `CLAUDE_CODE_STARTUP_FAILURE_RESULTS`, `CLAUDE_CODE_TMPDIR` | see sections 1 and 3; TMPDIR: "Claude Code appends `/claude-{uid}/` to this path". |

**Credential precedence** (authentication page): 1 cloud-provider creds; 2 `ANTHROPIC_AUTH_TOKEN`; 3 `ANTHROPIC_API_KEY`; 4 `apiKeyHelper`; 5 `CLAUDE_CODE_OAUTH_TOKEN`; 6 Anthropic profile/federation; 7 "Subscription OAuth credentials from `/login`."

**Stored login facts**: Linux → "`~/.claude/.credentials.json` with file mode `0600`". A stored claude.ai login has an end date and "Using Claude Code doesn't extend the login"; `claude auth status --text` shows `Sign-in ends: between … and …` (v2.1.318+); the result message carries `credential_expires_at`.

**Feature-flag side effects**: disabling telemetry/nonessential traffic turns flag fetching off; and "A clean environment on every run: ... every run is a first session" for flag-gated features — applies to a fresh config dir per conversation.

**Hosts** (https://code.claude.com/docs/en/network-config#network-access-requirements). Needed for a subscription `-p` run:

- `api.anthropic.com` — "Claude API requests, including the WebFetch domain safety check, feature flag fetches, and telemetry event logging"
- `platform.claude.com` — "OAuth token exchange, refresh, and revocation also go to this host for claude.ai accounts"
- `claude.ai`, `claude.com` — account authentication / sign-in (browser flow)

Optional / avoidable: `mcp-proxy.anthropic.com` (claude.ai connectors; off with `ENABLE_CLAUDEAI_MCP_SERVERS=false`), `downloads.claude.ai` (updates, plugin executables), `storage.googleapis.com`, `registry.npmjs.org`, `github.com` (plugin marketplaces), `api.github.com` ("Optional"), `raw.githubusercontent.com` ("non-interactive and cloud sessions never fetch it"), `http-intake.logs.us5.datadoghq.com` and `browser-intake-us5-datadoghq.com` (telemetry / error reports, optional), `code.claude.com` (doc lookups), `*.frame.claudeusercontent.com` (artifacts), `bridge.claudeusercontent.com` (Chrome).

Confidence: **high**.

---

## 7. Untrusted repositories in `-p`

Help text (2.1.332): "The workspace trust dialog is skipped when Claude is run in non-interactive mode (via -p, or when stdout is not a TTY, e.g. piped or redirected output). Only use this in directories you trust."

Headless page warning:

> If you omit `--bare`, `claude -p` runs the hooks in a project's `.claude/settings.json` and connects the MCP servers in its `.mcp.json`, even in a folder you've never trusted. You see no workspace trust dialog and no per-server approval prompt.

Table "What runs before you trust a folder", column "`claude -p` or the SDK, folder never trusted" (https://code.claude.com/docs/en/permissions#what-runs-before-you-trust-a-folder):

| Repository supplies | In `-p` |
| :- | :- |
| "Hooks in settings files, the `env` block and helper commands such as `apiKeyHelper`, and a project skill's hooks and `allowed-tools`" | **Used** |
| "`permissions.allow` rules and `additionalDirectories` in `.claude/settings.json`" | "Not used. Claude Code prints a `this workspace has not been trusted` warning to stderr" |
| Frontmatter hooks in a project subagent, a project `@skills-dir` plugin, `extraKnownMarketplaces` | "Not used" |
| Inline `mcpServers` in a repo subagent's frontmatter | "Not used" |
| "Servers in `.mcp.json`" | "Connected without asking, approved or not." |
| `headersHelper` on a `.mcp.json` server | "Not run." |

Also loaded by the `project` source (agent-sdk/claude-code-features page): "Project `settings.json` and hooks; project CLAUDE.md and `.claude/rules/*.md`; project skills, commands, and subagents" from "`<cwd>` and every parent directory for CLAUDE.md and rules; `<cwd>` and every parent directory up to the repository root for skills, commands, and subagents". `local` adds `CLAUDE.local.md` and `.claude/settings.local.json`. Project settings can also set `permissions.defaultMode` (not `auto`/`bypassPermissions`), `deny`/`ask` rules, `cleanupPeriodDays`, and an `env` block (a list of variables such as `CLAUDE_CONFIG_DIR`, `CLAUDE_CODE_OAUTH_TOKEN` is ignored there).

**How to stop each** (official list, same section):

> - Pass `--setting-sources user`, or set the SDK's `settingSources` without project settings, so Claude Code reads neither the project's settings files nor its `.mcp.json`
> - Start with `--bare` ... The project's `env` block and helpers such as `awsAuthRefresh` in its settings files still apply ...
> - Pass `--settings '{"disableAllHooks": true}'` to turn hooks off for that run. Setting it in your user settings alone isn't enough, because the repository's project settings take precedence over yours and can set it back to `false`
> - Add a `disabledMcpjsonServers` entry to reject a `.mcp.json` server by name in every session type

| Vector | Reliable off-switch |
| - | - |
| `.claude/settings.json` + `settings.local.json` (hooks, env, helpers, defaultMode) | `--setting-sources user` or `--setting-sources ""`; or `--restricted` ("loads only managed settings and `--settings`") |
| Project hooks specifically | the above; plus `--settings '{"disableAllHooks": true}'` (CLI outranks project) |
| `.mcp.json` servers | `--setting-sources` without `project`, or `--strict-mcp-config` (also drops `~/.claude.json`, plugin and claude.ai servers) |
| CLAUDE.md, `.claude/rules/`, `CLAUDE.local.md` (prompt steering, incl. parent dirs) | `--setting-sources` without `project`/`local`; `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`; `--safe-mode` |
| Project skills / commands / subagents | `--setting-sources` without `project` ("they don't load when you exclude that source"); `--disable-slash-commands`; `--safe-mode` |
| Plugins enabled by the repo | not used in an untrusted `-p` folder per the table; `--safe-mode` disables installed plugins |
| Auto memory, `~/.claude.json`, claude.ai connectors, managed policy | **not** controlled by setting sources: "`~/.claude.json` global config: Always read" → relocate with `CLAUDE_CONFIG_DIR`; `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`; `ENABLE_CLAUDEAI_MCP_SERVERS=false` or `--strict-mcp-config` |

Residual risk no flag removes: the repository's *content* (README, source comments, test output) still reaches the model as prompt injection, and any allowed Bash command runs repo code (`npm test`, `make`, git hooks). Docs: "`bypassPermissions` offers no protection against prompt injection or unintended actions." Only the outer sandbox bounds that.

Confidence: **high**.

---

## 8. Background sessions (`--bg`, `claude agents`, `attach`, `logs`, `stop`)

What they are (https://code.claude.com/docs/en/agent-view): "Each background session is a full Claude Code conversation that keeps running without a terminal attached". They are hosted by a per-config-dir **supervisor** daemon ("a background service that runs your background sessions"), state under `~/.claude/jobs/<id>/`, `~/.claude/daemon/roster.json`. "Agent view is in research preview. The interface and keyboard shortcuts may change as the feature evolves."

Not for the bridge's use case:

- "Claude Code rejects `--bg` combined with `-p` or `--print` before any session is created, because `--print` never starts the interactive session that `claude agents` attaches to."
- `--bg` "Checks workspace trust for the directory before it starts"; in a script: "the command exits with a `Workspace not trusted` error instead."
- `claude logs <id>`: "Print the background session's recent terminal output" — rendered terminal text, no JSON result, no `total_cost_usd`.
- `claude attach` needs a terminal. Idle sessions are stopped by the supervisor after about an hour and resumed on demand.
- Without acceptance recorded in user settings, `claude --bg --permission-mode bypassPermissions` is refused.

The one scripted surface: "`claude agents --json` is the supported way to read session state from outside Claude Code, for example from a status bar, a scheduler, or another Claude session that supervises background work." (fields `id`, `state` = `working|blocked|done|failed|stopped`, `status`, `waitingFor`, `sessionId`). "The files under `~/.claude/jobs/<id>/` are not a stable interface."

Interaction to avoid: `claude -p --resume <id>` on a session that is running in the background, with piped output or flags like `--output-format json`, "sends nothing and exits with status 1".

Verdict: human-facing parallel-work feature with a polling hook. Programmatic orchestration is `claude -p` (the "Agent SDK via the CLI") or the Agent SDK. Confidence: **high**.

---

## Open questions / could not verify

1. **Exit code when the result is `error_max_turns` / `error_max_budget_usd` / `is_error: true`.** Docs only say "non-zero code when the run fails". Decide from the result line, not the exit code; measure once.
2. **`json` + `--verbose` output shape** (array of all messages vs single object): binary hints at an array; undocumented today.
3. **Does `--restricted` skip project CLAUDE.md, skills, commands and `.mcp.json`?** Docs say it ignores settings files and tell you to add `--strict-mcp-config` for MCP; nothing about CLAUDE.md/skills. Assume they still load unless `--setting-sources`/`--safe-mode` is added.
4. **Does `--safe-mode` also ignore project `settings.json` keys other than hooks** (`env` block, `permissions.defaultMode`, deny rules)? Docs say "Authentication, model selection, built-in tools, and permissions work normally" — so probably not. Combine with `--setting-sources`.
5. **Does `--setting-sources ""` stop OAuth from working or change cleanup?** Credentials live in `.credentials.json`/env, not settings, so it should not; changelog 2.1.3xx fixed several `--setting-sources` side effects (cleanup skipped, excluded file "still supplying some settings"). Verify with `system/init` on 2.1.332.
6. **Whether `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` removes `CLAUDE_CODE_OAUTH_TOKEN`** (not in the example table; the rule is name/value shape) and whether its "isolated PID namespace" for Bash works inside an outer unprivileged bubblewrap.
7. **`Session ID … is already in use`**: exact trigger (existing transcript vs live process) not tested.
8. **Sharing one stored OAuth login across many config dirs** (copying `.credentials.json`): refresh behaviour with several copies is undocumented. `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` avoids the question.
9. **Policy**: the Agent SDK overview says "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK." A single-user bridge driving the owner's own `claude` CLI is not a product offered to others, but this is a terms question, not a technical one; I found no page that addresses the personal-automation case explicitly.
10. **Auto mode availability under `CLAUDE_CODE_OAUTH_TOKEN` + disabled feature flags**: docs say it needs a supported model and can be "turned off server-side"; if unavailable the run silently starts in Manual. Check `permissionMode` in `system/init`.

## Implications for the bridge design

1. **Do not use `--bare`.** It never reads OAuth, so it cannot run on the Max subscription. Build the lock-down from individual flags instead, and re-check when `--bare` becomes the `-p` default.
2. **Authenticate with `CLAUDE_CODE_OAUTH_TOKEN`** (from `claude setup-token`, one year) injected into the child env. A per-conversation `CLAUDE_CONFIG_DIR` has no `.credentials.json`, and this token also cannot fetch claude.ai connectors. Make sure `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are absent from the child env (in `-p` an API key always wins). Track expiry (`credential_expires_at` / `claude auth status`).
3. **Baseline command line** (to be validated against `system/init`):
   `claude -p --output-format stream-json --verbose --setting-sources "" --strict-mcp-config --disable-slash-commands --permission-mode <dontAsk|acceptEdits> --permission-prompts none --tools "<explicit list>" --allowedTools ... --disallowedTools ... --settings '{"disableAllHooks":true,...}' --max-turns N [--session-id <uuid> | --resume <uuid>]`
   with env `CLAUDE_CONFIG_DIR=<per-conversation>`, `CLAUDE_CODE_PROJECT_DIR_NAME=work`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, `ENABLE_CLAUDEAI_MCP_SERVERS=false`, `DISABLE_AUTOUPDATER=1`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`, `CLAUDE_CODE_DISABLE_CRON=1`.
4. **Repeat every lock-down flag on every `--resume`.** Tools, allow/deny rules, `--settings`, `--mcp-config` and the permission mode are not restored from the transcript. Only the system prompt is sticky (recorded on turn 1) — so put per-turn instructions in the prompt, not in `--append-system-prompt`, or pass `--system-prompt-snapshot off`.
5. **Parse the stream, not the exit code.** Take the last `type:"result"` line; branch on `subtype` + `is_error`; surface `permission_denials` to ChatGPT; read `session_id` from `system/init` (or pre-assign with `--session-id`). Ignore unknown event types. No result line + exit 143 = killed.
6. **Assert the lock-down at runtime.** On `system/init`, fail the turn if `mcp_servers`, `plugins`, `skills`, `slash_commands` or `tools` contain anything unexpected, or `permissionMode` is not what was requested.
7. **Own the limits.** `--max-turns` works (hidden flag) and gives `error_max_turns`; `--max-budget-usd` is a per-run cap on a list-price estimate and is of limited meaning on a subscription; there is no wall-clock limit, so the bridge needs its own timer (SIGINT first, then SIGTERM) and must expect an unfinished turn on resume.
8. **One writer per session.** Hold a per-session lock in the bridge; concurrent `--resume` of one ID silently loses messages. Use `--fork-session` for deliberate branches.
9. **Resume is cwd-independent but config-dir-bound.** Store `(session_id, config_dir, cwd)` per conversation; set `cleanupPeriodDays` (default 30) via `--settings` if conversations must live longer, or accept the 30-day horizon.
10. **Permission rules are not the security boundary.** Bash rules match command text only and Read/Edit deny rules do not bind subprocesses; bubblewrap + network policy is the boundary. Inside it, `dontAsk` + explicit allow rules gives predictable denials; `bypassPermissions` is only defensible if the sandbox has no credentials and restricted egress (allow `api.anthropic.com`, `platform.claude.com`; add `HTTPS_PROXY` if egress is filtered — no SOCKS).
11. **Skip background sessions.** `--bg` is rejected with `-p`, needs workspace trust, and exposes terminal text only.
