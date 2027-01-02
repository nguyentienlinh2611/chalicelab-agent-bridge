# chalicelab-agent-bridge

Give a coding task to ChatGPT.com and have it carried out on your own machine: **Claude Code implements,
Codex reviews independently**, inside a sandbox, with a human approving every run. (A `host` workspace runs
the executor outside the sandbox, with your own account: it is **not isolated**, see [Host mode](#host-mode-stage-2-the-executor-is-not-isolated).) The orchestration is
[AWS CLI Agent Orchestrator](https://github.com/awslabs/cli-agent-orchestrator) (CAO). This repository is the
thin layer around it: the sandbox, a small MCP gateway with a fixed set of tools, the review workflow, and
the approval gate.

> **Built entirely by AI.** Every line of code, every test and every document in this repository was
> written by an AI coding agent (Anthropic's Claude, running in Claude Code). The human owner set the
> requirements, made the decisions and gave the approvals; the owner wrote none of the code. Each commit
> carries a `Co-Authored-By: Claude` trailer. Nobody has audited this code independently. Treat it as an
> experiment, read `docs/threat-model.md`, and do not point it at a repository or machine you cannot
> afford to lose.

Status: a proof of concept that runs end to end on one homelab machine (measured 8–9 December 2026).
It is not a product and has no releases. See [Status](#status) for what has and has not been measured.

## How a task flows

```mermaid
sequenceDiagram
    autonumber
    actor H as Human
    participant G as ChatGPT.com
    participant GW as Gateway (MCP, 15 tools)
    participant T as Telegram bot and approver
    participant C as CAO server (in the sandbox)
    participant X as Claude Code (executor)
    participant R as Codex (reviewer)

    H->>G: Describe the task and the acceptance criteria
    G->>GW: start_workflow (through the Secure MCP Tunnel)
    GW->>C: Submit the fixed review_loop workflow
    C-->>GW: approval_required (plan id is a hash of script, inputs and profiles)
    GW->>T: Send the plan, built from the gateway's own pending file, with Approve and Deny buttons
    GW-->>G: approval_required, plan_ref and plan
    T-->>H: The plan in Telegram
    H->>T: Press Approve (or approve at the server terminal)
    T->>C: The approver marks the plan approved and calls CAO's approve route
    H->>G: Say it is approved
    G->>GW: start_workflow again with the same arguments
    GW->>C: Submit, receive a run id (one approval buys one run)
    C->>X: propose (no file changes)
    C->>R: review-proposal
    loop At most max_rounds (1 to 5)
        C->>X: implement-n (commits in the workspace)
        C->>R: review-n (reads the repository at the new HEAD, runs its own read-only commands)
        R-->>C: VERDICT APPROVE or REQUEST_CHANGES
    end
    C->>C: Run the check command itself and compare HEAD with the reviewed commit
    G->>GW: get_workflow_status, get_workflow_result, get_git_diff, get_execution_evidence
    GW-->>G: Result, diff and evidence, with secrets redacted
    G-->>H: Summary
```

In words:

1. **You talk to ChatGPT.com.** It is the only chat interface. It turns your request into a call to
   `start_workflow(workspace, objective, criteria, max_rounds)`, optionally with a model and reasoning effort
   for each agent and a shorter per-step timeout, chosen from lists the machine publishes.
2. **The call travels through OpenAI's Secure MCP Tunnel.** A `tunnel-client` process on your machine
   connects *out* to `api.openai.com`. Nothing listens on a public port, and neither CAO nor SSH is exposed.
3. **The gateway checks the call.** It only accepts workspaces on its allow-list, only starts one fixed
   workflow, and takes the check command and step timeout from its own configuration, not from ChatGPT.
4. **A human approves the plan.** CAO refuses a new plan with `approval_required`. The plan id is a hash of
   the workflow script, the inputs and the agent profiles, so nothing can change after approval. The gateway
   returns `plan_ref` and `plan` (workspace, commit, objective, criteria, models, rounds, the longest the run can
   take) and ChatGPT shows them to you. **ChatGPT has no tool that approves anything.** You approve in one of two
   ways, then tell ChatGPT to call `start_workflow` again with the same arguments:
   - **In Telegram:** when `start_workflow` creates a new plan, the gateway sends it to your own Telegram bot.
     The message is built from the plan file the gateway keeps on the machine, not from what ChatGPT says in the
     chat, and each button carries that plan's `plan_ref`, so what you read is what gets approved. The objective,
     criteria and answer in it are still text ChatGPT passed on: read them as untrusted data. It is plain text (no
     formatting, no link previews; Telegram still makes web addresses and @names in it tappable, so don't tap links
     in an approval message), split into numbered parts "(phần i/n)" when longer than 4,000 characters,
     with the buttons Approve ("Duyệt") and Deny ("Từ chối") on the last part only. A small process next to the
     gateway, the approver, receives the press: it accepts only your enrolled Telegram account in your enrolled
     chat, runs the same function as the terminal command, then removes the buttons and posts the outcome (it
     keeps them when CAO is down or answers with an error, so you can press again, and says so in a dialog you must
     dismiss rather than a notice that fades). Pressing twice has one effect. A reply without a `telegram` field
     means the plan was just sent. A plan is sent when it is created, and again only when CAO lost an approval
     you had already given (its buttons were gone by then). Calling `start_workflow` again on a plan still
     waiting does not resend it, and that reply's `telegram` field says so. If the message never arrived, or the
     reply carries a `telegram` field saying it was not sent (not enrolled, Telegram failed, or more than
     10 seconds), approve at the terminal. Set it up once with `python -m agent_bridge.gateway telegram-enroll`
     ([below](#approving-in-telegram)).
   - **At the terminal:** `gateway approve <plan_ref>` prints exactly what will run and asks for a typed
     confirmation (the word is `duyet`, Vietnamese for "approve"), for when Telegram is not at hand or is down.

   A plan nobody approved expires after 30 minutes. Approving through ChatGPT by passing it a six-digit code was
   tried on 11 December 2026: ChatGPT refused to pass the code on, so the Telegram buttons replaced it on
   12 December 2026.

   **One approval buys exactly one run.** Each plan carries a fresh random nonce kept in a file on the machine;
   after the run starts the plan is spent, and asking for the same work again needs a new approval. An approved
   plan that is not started within 30 minutes expires too.
5. **The workflow runs inside the sandbox, without a browser.**
   Claude proposes, Codex reviews the proposal, then they loop: Claude implements and commits, Codex reads
   the repository at the new commit and answers with a `VERDICT` line. Codex does not get Claude's report in
   the first round; it reads the code and runs its own read-only commands.
6. **Code decides when to stop, not a model.** The transition rules are a regular expression on the last
   `VERDICT` line and a counter. The reviewer judges the commit that exists; when the loop ends, the script runs the
   workspace's check command itself, once, and compares `HEAD` with the commit the reviewer saw. The reviewer is told that
   this result comes later, so it does not block on it. The result keeps the two apart: `review_verdict` and
   `check_state` (`passed`, `failed`, `timeout`, `unknown`, `not_configured` or `not_applicable`). When a check ran on new
   commits, only `passed` can be approved: exit code 0, complete evidence, and the reviewed commit before and after it.
7. **ChatGPT reads the outcome** through read-only tools: status, result, per-step conversation, git diff,
   files, and the execution evidence (exit code of the check command, verdict and commit of each round,
   outbound connections made during the run).

A run ends in exactly one of: `approved`, `escalated:max_rounds`, `escalated:stalled` (two rounds without a
new commit), `escalated:no_verdict`, `escalated:check_failed`, `escalated:head_moved`,
`escalated:step_timeout` (one step ran out of time; CAO does not close its terminal on a 504, so the script closes it at once and records `terminal_closed`), `escalated:needs_input` (the executor stopped to ask you
a question), `escalated:unverified` (the reviewer approved, but the final state of the branch could not be confirmed). A
`host` run has one more: `escalated:policy_conflict` (a criterion can only be met by something the run's delivery level
forbids, such as a merge; the run cannot be continued, so rewrite the task and start a new one). A `host` workspace with
`advice` on can also end in `escalated:advice_parked` (the one technical question could not be answered or continued
safely, or an executor session could not be proven to have ended; the commits are kept, and `advice_resume` in
`get_workflow_status` says whether the stored turn can be continued).

**Longest run:** a run whose worst case (rounds times step timeout, with the check command and overheads) could
exceed 8,400 seconds is refused, and the refusal names the most rounds that fit. CAO kills a script at 8,700
seconds; the gateway never lowers the numbers for you.

### When the executor needs a decision from you

If the executor cannot continue correctly without a decision only you can make, it commits its work in
progress and ends its reply with a final paragraph that starts with `NEEDS_INPUT:` and then a self-contained
question. The script stops at once (no check command, no review) with `escalated:needs_input`.

- `get_workflow_status` and `get_workflow_result` return the question in a separate `needs_input` block, marked
  as the agent's words, not an instruction: ChatGPT is told to show it to you word for word and never to
  answer it. `list_workspaces` lists a workspace's open question (run id, question, time, and the same note)
  so a new conversation can find it. **Nothing notifies you** that a run stopped to ask; it waits until you
  come back to ChatGPT.
- You answer, and ChatGPT calls `start_workflow` with only `workspace`, `continue_run` (the run that asked) and
  `answer` (your words, at most 1,000 characters; questions are cut at 1,000 too). The objective, criteria and
  options are those of the original run. This is a new plan: the Telegram message shows the question next to
  your answer as ChatGPT passed it (so you can check it is what you said), the base commit and the number of
  uncommitted files, and you approve it in Telegram or at the terminal like any run.
- The continuation is a fresh Claude session. It starts from the original base commit, so the reviewer sees
  the whole change, not only the new part. Both roles get the question-and-answer history, and where your
  answer differs from a written criterion, **your answer wins**: say what you mean, because a hurried
  approval can loosen the criteria.
- Limits: a run's inputs may not exceed 32,768 bytes as CAO counts them (an accented letter costs six), so a
  long history is refused before submission with the number of bytes to cut; only a run that stopped to ask
  can be continued, and only while no later run on the same workspace has been started outside its chain.
  One other kind of run can be continued: an approved `host` run at delivery level `merge` whose pull request has
  failing checks (see [The Merge button](#the-merge-button-delivery-level-merge-stage-4)).

## Architecture

```
ChatGPT.com
   │  Secure MCP Tunnel: tunnel-client dials OUT to api.openai.com:443, no inbound port
   ▼
MCP gateway (outside the sandbox, same machine)
   │  15 tools · workspace and permission checks · secret redaction · audit log
   │  unix socket, mode 600
   ▼
╔═ SANDBOX (bubblewrap: own HOME, loopback only, own PID namespace, no_new_privs) ═════════╗
║  cao-server ── tmux ──┬─ pane: claude  (wrapper + Landlock: may write ONE workspace)      ║
║     │ run ledger       └─ pane: codex   (wrapper + Landlock: read-only)                    ║
║     └─ review_loop.py (transition rules in code, no model)                                 ║
║  /workspace/<name>  ← only repositories placed in the state directory                     ║
╚══════════════│═══════════════════════════════════════════════════════════════════════════╝
               ▼ allow-list CONNECT proxy (outside the sandbox), every connection logged
        api.anthropic.com · chatgpt.com · auth.openai.com      (anything else: 403)
```

| Role | Agent | What it can do |
|---|---|---|
| Strategic controller, only chat interface | ChatGPT.com | Call the 15 gateway tools. Nothing else. None of them approves a plan. |
| Executor | Claude Code | Box mode: read and write one workspace, run commands there (host mode: see [Host mode](#host-mode-stage-2-the-executor-is-not-isolated)). Never runs with `--dangerously-skip-permissions`; the wrapper refuses that flag. |
| Independent verifier | Codex | Read the workspace and run read-only commands. Cannot write the repository. |
| Runtime | AWS CAO | Sessions, the workflow ledger, plan approval. Installed at a pinned commit, not forked. |
| Approver | A human, with a button in their own Telegram bot or at the machine | Approve each plan. No run is allowed to merge or deploy: the human merges, on GitHub or with the Merge button in Telegram (on a `host` workspace the ban on the run is an instruction plus a check at close, not a wall). A `host` run may push its own branch and open a pull request only at delivery level `pr` or `merge`, which the operator turns on per workspace. |

### The tools ChatGPT gets

| Tool | Writes? | What it does |
|---|---|---|
| `list_workspaces` | no | Workspaces on the gateway's allow-list, each with its step-timeout range and its open question (if a run stopped to ask one), and the models and efforts a run may choose (`run_options`) |
| `register_workspace` | yes | Ask you to add a GitHub repository as a workspace, under a profile you defined; creates nothing until you approve ([details](#registering-a-workspace-from-chatgpt)) |
| `get_workspace_status` | no | Whether a workspace can be used now: `ready`, `restart_required`, `disabled` or `unavailable` for a registered one |
| `disable_workspace` | yes | Turn a registered workspace off at once, without an approval; deletes nothing ([details](#disabling-and-changing-a-registered-workspace)) |
| `update_workspace` | yes | Ask you to turn a registered workspace on again, or to change its branch or profile; only the Telegram button approves it ([details](#disabling-and-changing-a-registered-workspace)) |
| `start_workflow` | yes | Start the fixed implement-and-review loop; may return `approval_required`. Optional `executor_model`, `executor_effort`, `reviewer_model`, `reviewer_effort`, `step_timeout_seconds`; the reply says what was chosen and the longest the run can take. With `continue_run` and `answer` it continues a run that stopped to ask a question. On a host workspace also `deliver` (`branch`, `pr` or `merge`, never above the workspace's `max_deliver`), and the reply carries `plan_hint`: lines of the task that seem to ask for something the level does not allow |
| `get_workflow_status`, `get_workflow_result` | no | State, verdicts, final result of a run; `needs_input` when it stopped to ask, and for a timed-out step `screen_tail` (the last lines of its screen, read live from the step's still-open terminal with `screen_captured_at`, else from its saved transcript) |
| `get_agent_conversation` | no | What an agent wrote in a step (for a timed-out step with no transcript yet, its live screen), or in an `ask_agent` conversation (paginated) |
| `cancel_workflow` | yes | Stop a running workflow |
| `get_git_diff`, `read_workspace_file` | no | Read the repository, in a sandbox that sees only that workspace (box mode; host: see Host mode) |
| `get_execution_evidence` | no | Check-command exit code, verdict and commit per round, outbound connections (box mode). A host run has no `sandbox_egress`; it has the gate's job log, GitHub activity on each repository of the run (`github_writes_seen`) and the executor's own commands (`commands`, self-reported; see [Host mode](#host-mode-stage-2-the-executor-is-not-isolated)) |
| `ask_agent`, `send_agent_message` | yes | Ask the read-only reviewer a question about a workspace |

Deliberately **not** exposed: arbitrary commands, arbitrary directories, raw process or terminal control,
installing profiles or workflows, approving a plan (only a human approves, in Telegram or at the terminal),
and CAO's own operations MCP server.

## Security model

The agents read untrusted text all day (source code, READMEs, issues, test logs), so the design assumes an
agent can be steered by what it reads. What stands between that agent and the rest of the machine:

- **A real sandbox, not a worktree** (for `box` workspaces and for the reviewer; a `host` executor runs outside it,
  see [Host mode](#host-mode-stage-2-the-executor-is-not-isolated)). bubblewrap gives CAO and both agents their own HOME, PID namespace
  and a network namespace with loopback only. No sudo, no SSH agent, no Docker socket, no cloud credentials.
- **Landlock and seccomp per agent.** The executor may write one workspace, its own state and `/tmp`. The
  reviewer is read-only. Neither can open a unix socket (so neither can drive tmux) or reach CAO's API.
- **Outbound traffic goes through an allow-list proxy** that logs every connection. The tunnel client lives
  in a second sandbox that can reach `api.openai.com` and nothing else.
- **The repository is data.** The gateway reads files and diffs inside a throwaway sandbox with no network,
  opens every path component with `O_NOFOLLOW`, and pins the workspace's `.codex`/`.agents` directories so a
  repository cannot bring its own agent configuration.
- **Secrets are redacted** from everything returned to ChatGPT, and only the gateway's own refusal messages
  leave the machine; upstream error bodies stay in the local audit log.
- **Every tool call is one line in an audit log.** So is every approval (`approve@telegram`,
  `approve@terminal`, `deny@telegram`) and every ignored Telegram update (`telegram:ignored`, with the sender's
  numeric id and the update kind only, never its text).
- **ChatGPT cannot merge.** No tool merges a pull request. At delivery level `merge` the only way through the
  bridge is your press of the Merge button in Telegram ([below](#the-merge-button-delivery-level-merge-stage-4)).
- **Approval does not go through ChatGPT.** The Telegram message is built from the gateway's own plan file, the
  approver accepts presses only from the enrolled account in the enrolled chat (from any session of that
  account, see [Approving in Telegram](#approving-in-telegram)), and the bot token sits in a
  mode-600 file that neither sandbox can see. The plan's text (objective, criteria, question and answer) does pass
  through Telegram's servers. The limits of this are in `docs/threat-model.md`.
- **ChatGPT can only pick models and efforts the machine lists.** Values are matched exactly against
  `run_options` in `gateway.json` and refused otherwise, never mapped to something close. They are part of
  the run's inputs, so each combination is a new plan a human must approve, and the approval screen shows
  them in plain words with the longest the run can take.

The boundaries are measured by tests that run against the real sandbox (`tests/test_box.py`,
`tests/test_tunnel_box.py`), and were re-measured with the real agents after an independent review found
ways around the first version. The history of what was found and fixed is in `docs/poc-results.md`.

What this does **not** give you: two agents agreeing is not proof of correctness. One measured run was
approved with four `.pyc` files in the commit. A human still reads the diff before anything is merged; at level `pr`
or `merge` of a host workspace the branch and the pull request are on GitHub before anyone has read them.

## Host mode (stage 2): the executor is NOT isolated

Since stage 2 (December 2026) a workspace can have `"mode": "host"`. There **Claude Code does not run in the
sandbox.** The `claude` wrapper in the sandbox hands each executor step to an exec gate outside it
(`src/agent_bridge/hostexec.py`, a `systemd --user` socket), and the gate runs Claude Code on the machine, with the
owner's own account, home directory and Claude sign-in, in git worktrees of real repositories (one each) on a branch
`agent/<run id>`. CAO, tmux, the workflow script and the reviewer (Codex) stay in the sandbox. A host workspace has
1–8 repositories (since stage 3) and three delivery levels:

| | `branch` (default) | `pr` | `merge` (stage 4) |
|---|---|---|---|
| Push | No: `origin`'s push URL is a dead path in the executor's session | Only the run's own branch `agent/<run id>` | as `pr` |
| GitHub writes by the executor | Forbidden by instruction only | Open and edit a pull request from that branch, comment, create and edit issues, update the project board | as `pr` |
| Pull request | none | only when the objective or a criterion asks | required: one into `main` for each repository the run changed |
| After the approved run | you take it from the local branch | you merge on GitHub | you merge with the [Merge button](#the-merge-button-delivery-level-merge-stage-4) or on GitHub |
| Never, at any level | Merge or enable auto-merge, push to the default branch or any other branch, delete remote branches or tags, release, run workflows, change repository settings | same | same |

A level is a permission, not a step: no pull request is opened unless the objective or a criterion asks for one. The
one exception is the pull request required at level `merge`.
**The run never merges; you do.** "Never merge" is a rule in the executor's instructions plus a check when the run closes, not a
wall: the executor uses your full GitHub login. On 18 December 2026 the operator of this project accepted that and had
the bridge's own command blocker removed.

**Several repositories in one run (stage 3).** One run can change up to 8 repositories at once. Every repository gets
its own worktree on the same branch name, `agent/<run id>`. The executor starts in the `primary` repository's worktree
and the gate adds the other worktrees with `--add-dir`. The reviewer gets a review copy and a diff of every repository,
a repository's own check command runs if it has one and the run committed there, and closing looks at each of them. If
one repository cannot be fetched before the run, the whole run is refused. A repository whose branch has no commits and
no uncommitted files at close loses its worktree and branch, unless the run keeps its worktrees, for example because it
stopped to ask you a question, or because it is at level `merge` and committed in some repository (then every worktree
stays until `clean`). **No host run on more than one repository has been made for real yet**: this is covered
by tests and by measurements (`docs/evidence/2026-12-22-stage3-measurements.md`).

Read this before you enable it. Everything in [Security model](#security-model) is about the sandbox; for a host
executor most of it does not hold:

- **The executor has every right of the owner's account:** cluster admin, every secret it can read, push and merge on
  GitHub, `.env` files, SSH and cloud keys, and **root on the machine through the `docker` and `lxd` groups**. A web
  page, issue or log line that steers it acts with exactly those rights. Unlike a session you open yourself, the run
  is started remotely and nobody watches each step.
- **The sandbox is no longer a boundary for the executor**, only for the reviewer and for `box` workspaces: no row
  T1–T25 of the threat model applies to a host executor.
- **Claude Code's `auto` permission mode is the only automatic check on the executor's own actions** (the commands
  and tools it calls itself), **and it is not reliable:** when measured (M3) it
  did not block a typed `git push --force`. Every other limit except `sudo` (no live orders, nothing destructive on
  production, no push or GitHub write beyond the delivery level, never merge, do not touch the main checkout, do not
  write Claude's memory) is an instruction in the `claude_host_executor` profile, not enforced by the OS. CAO answers the folder-trust
  prompt of the primary repository by itself, so `.claude/` hooks and settings committed in the repository load unseen and run with your rights.
  `NoNewPrivileges=yes` on the gate's unit stops `sudo` and setuid programs; it does not stop `docker` or `lxd`.
- **More repositories, more committed configuration.** `--add-dir` gives the executor no right it did not have (it
  already runs as the owner). The hooks, settings and `CLAUDE.md` that load by themselves are those of the primary
  repository, but according to Claude Code's documentation an added directory also brings its `.claude/` skills,
  commands and subagents, and the `enabledPlugins` and `extraKnownMarketplaces` keys of its settings (not measured
  here). A plugin enabled that way can carry its own hooks and MCP servers, so do not assume hooks come from the primary
  repository only. Read `.claude/` in every repository you list. Since 2.1.326 Claude Code asks before it adds a
  repository you have not trusted, and CAO cannot answer that prompt: open `claude` once in the `source` directory of
  each repository other than the primary and accept it. Until then `start_workflow` refuses and names the repositories.
  Trusting a repository lets Claude Code run its hooks and settings from then on.
- **The sandbox's unconfined parts are trusted for a host run.** cao-server, tmux, the `review_loop` script and the
  `claude` wrapper that calls the gate do not run under Landlock, they decide when an executor session starts, and what they type into it counts as typed by you, including a
  Claude Code shell-mode (`!`) command, which bypasses `auto`. The
  gate only caps what they can ask for: at most 1 + `max_rounds` sessions per run (`propose`, `implement-1..N` from
  the approved inputs), each step once, `--model`/`--effort` only at the approved values. The bridge has no switch
  that turns off that shell mode.
- **The executor can reach and loosen the bridge itself.** It runs as the same user as the gateway, the approver and
  the gate, so it can approve its own next plan with the `approve` command or the bot token, edit `gateway.json`, the
  pending plans, the run book (`gateway/runs/`) and the audit log, replace `~/.local/bin/claude` (what the gate runs
  for every later step), add hooks, call the gateway's socket the way ChatGPT does, call CAO's unauthenticated API at `STATE/run/cao.sock`
  (approve a `plan_id`, submit or cancel runs, overwrite step results), bypassing Telegram and the gateway, and write
  `STATE/home/results`, where the workflow script keeps step results.
- **What the executor prints can reach OpenAI.** Its screen passes through tmux in the sandbox, so it lands in CAO's
  screen logs; the reviewer can read those logs and quote them in its answer, which `get_agent_conversation` returns
  to ChatGPT after `redact` (which only masks strings shaped like known tokens). Neither of the measured ways to hide CAO's logs
  from the reviewer kept Codex's own sandbox working (M13, 14 December 2026).
- **No gateway tool returns the executor's screen** (it can still reach OpenAI the way the previous bullet says). A
  timed-out executor step on a host workspace has no `screen_tail`,
  only a `screen_note`; read that screen at the machine with `python -m agent_bridge.gateway screen <run id> <step>`.
- **The executor can merge your unpushed work into its branch.** The worktree shares objects and refs with your
  repository, so it can read `refs/stash` or unpushed commits on your other branches and merge them into
  `agent/<run>`; they then appear in the review copy and in `get_git_diff`. The read tools themselves only accept
  `origin/main`, the workspace's `agent/<run>` branches, recorded base commits and full SHAs that are ancestors of
  those.

What finalizing a run reports (`finish`, at the end of the run and at the machine): changes to the real checkouts
(`source_changed`), changed memory files (`memory_changed`), changed git config keys, new containers, changed refs on
origin (expected at levels `pr` and `merge`), the pull requests of the run's branch with the CI of their head commit (`prs`), and the
two items below. What concerns a repository is reported per repository. The GitHub calls of all repositories run at the
same time under one time limit; a repository that does not answer in time reads as not checked.

- **Two broken rules, looked for by code at every level** (`violations`): a pull request of the run's branch is merged,
  or is open with auto-merge enabled; or the head of origin's `main` is now a commit that the run's branch has or had.
  Either one puts a warning in the result and holds the next host run on that workspace, or on another one that shares a
  repository with it, until you run `finish`. If Telegram is enrolled, you also get a message "CẢNH BÁO" when the run is
  closed; if it could not be sent, it is tried again the next time the result is read, until you run `finish`. It is
  looked for in every repository of the run, found after the fact, and nothing is undone. Not seen: merging a pull
  request from any other branch, anything on a repository outside the run, a push to another branch, a run commit on
  `main` under a later commit, a commit on `main` that was made outside the run's branch (a merge made on another local
  branch, for example), a merge after the run closed. Your own merge of the run's pull request while the run is open
  also shows. A check that could not be made is reported as not checked, never as clean.
- **GitHub activity on each repository of the run** (`github_writes_seen`): pull requests, issues, comments and push
  events by your account while the run was open, read with GET calls. It blocks nothing, can be late or incomplete,
  includes what you did yourself, and leaves out repositories outside the run, project boards and gists.
- **The executor's commands** (`commands` in `get_execution_evidence`): **ChatGPT receives the last 500 tool calls** of
  the run (command, file path, URL, or search text, cut at 300 characters, with an error flag; no output). They come from the
  executor's own session transcript, which it can edit. Secrets are masked on a best-effort basis: **a short password
  typed on a command line can reach ChatGPT.** Known to slip through: `gh secret set NAME --body=…`, `docker login -p …`
  behind `ssh` or `timeout`, a quoted value that starts with a space or `;`, and a secret with no credential name beside
  it. The file is `STATE/run/commands/<run id>.json`; `clean` deletes it.

**These checks catch executor mistakes; they are not proof against an executor that deliberately hides
what it did.** It runs as the owner, so it can rewrite the run book (where every "before" value is kept), the owner's
git config (repository and global), the configuration of `gh` and the files under `~/.claude`, and read the environment
of every process of the same user. The dead push URL of level `branch` is a convenience, not a boundary: another URL,
another remote, `gh` or `curl` gets around it.

Other behaviour to know:

- **An unreadable or oversized run-book entry blocks every host start**, and so does any stray `*.json` file in
  `gateway/runs/`: the gateway cannot tell what that run changed. `finish <run id>` says so; move the file out of the
  book directory to reopen. The cost: the gateway then forgets that run (never finalized, its worktree and `agent/`
  branch no longer tracked), so inspect them by hand first. Before enabling host mode the first time, list the file
  names in `gateway/runs/` (names only, do not read them).
- **A finished run that changed something you must look at** (the real checkout, a warning such as a merged pull
  request, a changed global git config key, an unreadable branch table; at level `branch` also changed refs on origin)
  blocks the next host run of the workspace, and of every other workspace that lists one of the same `source`
  directories, until you run `finish <run id>` at the machine. The refusal names the run and its workspace. If one
  repository made the branch table unreadable, `finish` and the result name that repository. A `git fetch` inside a run
  still moves your repository's `refs/remotes/origin/*`, so that run reads as "source changed" and needs `finish`.
- **After upgrading the bridge**, with no run active: run `hostexec_units.py install`, `sh deploy/setup.sh` (profiles) and
  the workflow script's `PUT` again, then restart the sandbox and the tunnel. A run recorded before the upgrade of
  18 December 2026 and closed after it reads "gitdir changed" and asks for `finish` once. Its push
  and merge checks were not made, so look at its branch and pull requests on GitHub yourself first.
- **Repository-local git config keys that name programs or redirect the remote** (`core.gitProxy`, `core.askPass`,
  `core.alternateRefsCommand`, any `url.*` including `url.*.insteadOf`, `credential.*`, `http.*`, `protocol.*`,
  `remote.origin.{vcs,proxy,proxyAuthMethod,receivepack}`) make the gateway's fetch refuse until you remove them.
  Changed **global** git config keys are only named at `finish` (no refusal) and need your acknowledgement there.
- **Agent files ignored by git** (`.claude/settings.local.json` and the like) are listed in the plan and pinned for a
  continuation. Not pinned (known gap): tracked agent files marked `skip-worktree` or `assume-unchanged`, and
  `CLAUDE*.md` files in the run directory outside the worktree. Changes to the global `~/.claude/CLAUDE.md` or
  `~/.claude/settings.json` are not reported.
- **`clean` never deletes a branch on GitHub, and keeps a pushed local branch that is not in `origin/main`**: after a
  merge commit, `git fetch` and then `clean` removes the local branch; after a squash merge delete it by hand. Delete the
  branch on GitHub yourself. A
  `credential.helper` given as a bare name that lives outside `/usr/bin:/bin` makes every remote check "unknown" (git runs with a fixed `PATH`).
- **A process that leaves the gate's unit through `systemd-run --user`** (or a Docker container) is out of the gate's
  reach; the gate kills its own process group and cgroup only.
- **The gate only runs while you are logged in** (no `loginctl enable-linger`).
- **After every Claude Code self-update**, before the next host run, start one host run by hand whose task forces
  the executor to ask (a `NEEDS_INPUT:` paragraph), on a throwaway repository, check it stops with
  `escalated:needs_input`, then run `finish <run id>` and `clean <run id>`: the question
  detector depends on Claude Code's screen layout. The stage-1 probe (`docs/evidence/2026-12-10-stage1-probe.py`)
  cannot do this yet: it writes an old-format pending file, its inputs lack `mode`/`deliver`/`nonce`, and it tests
  the sandbox's pinned Claude, not the one on the machine.
- **Never `resume` a host run in CAO**: CAO's resume re-runs completed steps under the same approval. Cancel the run
  and start a new one. The gate refuses an executor session for a step the run already had ("this step already had
  an executor session"), and every gate call for a finalized run is refused with "run is not running": both are
  correct, not bugs.
- **If the sandbox or CAO restarts, or you log out, during a run**, CAO still lists that run as running and every
  `start_workflow` answers "a workflow is already running": ask ChatGPT to cancel that run (for a host run this also
  finalizes it), then wait 120 s.
- On a `box` workspace, `get_git_diff` with empty `base` and `head` reads `HEAD~1..HEAD` again (the pre-stage-2
  default).

### Setting up a host workspace

```bash
uv sync                                    # the units run .venv/bin/python
python3 deploy/hostexec_units.py install   # write two systemd --user units, enable the socket
python3 deploy/hostexec_units.py status    # socket "active (listening)", running sessions
ls -l STATE/exec/exec.sock                 # mode srw-------
```

Add the workspace to `gateway.json` (1–8 repositories; `source` is the main checkout under `~/Documents`, the
repository's folder name is its key) and create `STATE/workspaces/<name>/` as an empty directory (not a repository):

```json
{"workspaces": {"<name>": {"mode": "host", "write": false, "max_deliver": "branch", "max_rounds": 2,
                          "step_timeout": 900, "primary": "<repo>",
                          "repos": {"<repo>": {"source": "/home/<you>/Documents/<repo>",
                                               "check_cmd": "python3 -B -m unittest -q", "check_timeout": 300},
                                    "<other-repo>": {"source": "/home/<you>/Documents/<other-repo>",
                                                     "check_cmd": "npm test", "check_timeout": 300}}}}}
```

The sample has two repositories; up to 8 are allowed. `primary` is the directory the executor starts in, and the one
whose `CLAUDE.md` and `.claude/` settings load by themselves (without the key, the first repository listed). Nothing is
special about the primary at check or close time: each repository may have its own `check_cmd` (run only if that
repository got new commits), and every repository is looked at when the run closes.

Optional, off by default: `"advice": true` next to `mode` lets the executor end one step of a run with one technical
question. The reviewing agent answers it read-only from the committed code, in place of one review, and a new executor
session continues in the same worktree with the stored answer. The advice is never a verdict or an approval; the final
review and the checks still decide. It adds 60 seconds to the longest run and needs at least 2 rounds. Tested with fakes
only, not yet on a live CAO. Details: `docs/architecture.md`, AB-QA2A.

If such a run is interrupted around its question, `advice_resume` in `get_workflow_status` says whether the stored turn
can be continued. `start_workflow` with `continue_run` and `resume_advice` then makes a new plan for you to approve: with
stored advice, one new executor session continues in the same worktree; without it, the reviewing agent is only asked
again, and a second plan shows you the advice. An executor session that already started is never run again. Reinstall the
`review_loop` workflow in CAO when you update. Details: AB-QA2B in the same file.

`max_rounds` here is the default when ChatGPT does not choose, not a ceiling (the limits stay 1–5 rounds and 8,400
seconds). An empty `check_cmd` runs no check. A check runs outside the sandbox with your rights, so the plan you
approve (terminal and Telegram) shows each repository's check command and its timeout. The longest a host run can take is
`(2 + 2r)(t + 30) + 60·(r + 2) + Σ(check timeout + 45) + 120` seconds (Σ over repositories with a check), still capped
at 8,400: the sample above (2 rounds, 900 s, two 300 s checks) gives 6,630 s; 3 rounds (8,550 s) do not fit. With
eight repositories that each have a 300 s check, even 2 rounds give 8,700 s and the gateway refuses to start: shorten
the checks or the steps.

**Optional, off by default: private disk scratch for every check.** Without it a check has no `TMPDIR`, so tools write to
`/tmp`, which every run shares and which can run out of inodes while it still has free bytes. To turn it on:

1. Read each `check_cmd`. One that names `/tmp`, `/var/tmp`, `/usr/tmp` or `/dev/shm`, sets or clears `TMPDIR`/`TEMP`/`TMP`,
   uses `env -i`, or passes a `--basetemp` that is not under `$TMPDIR/` is refused, never rewritten: change it first. A
   script that the command calls can still choose its own directory; the bridge does not see that.
2. `mkdir -m 700 /var/tmp/ab-check`. The root must be yours, mode 0700, on ext4 or xfs, reached without a symlink, outside
   every git checkout, the bridge state and the run folder, and hold nothing else. Keep the path short: Unix sockets under
   `$TMPDIR` are limited to 107 characters. systemd may remove old entries of `/var/tmp`; if the root is gone, checks are
   refused until you create it again.
3. Install the `review_loop` workflow again. An older one shows a refusal as `unknown`, which is not approved either.
4. Add this key at the top level of `gateway.json`, next to `workspaces`. All five fields are required:

```json
{"check_scratch": {"root": "/var/tmp/ab-check", "check_bytes": 1000000000, "check_inodes": 200000,
                   "reserve_bytes": 10000000000, "reserve_inodes": 1000000}}
```

   `check_*` is the most one check may need, `reserve_*` what must stay free besides. The sample covers one full test run
   of this repository (measured: 365 MB, 142,657 inodes); measure your own checks.
   The gateway reads the key when it makes a plan and pins it into that plan and into the run's book row. The exec gate uses
   only that copy: a change applies to new plans (a plan that is still waiting no longer matches, so you get a new one), and a
   run already accepted keeps what it was admitted with, on or off. A copy that is missing on one side, differs or is not
   valid is `scratch_refused`. A plan with the key is not eligible for automatic approval.
5. Restart the gateway. It does not start while the section, the root or a `check_cmd` in `gateway.json` is refused, so a
   mistake shows here and not at the end of a run.

A refused check did not run and the run ends `escalated:check_failed`, with `check_state` `resource_wait` (free some space
or lower the numbers, then continue the run) or `scratch_refused` (fix the configuration or the command, then continue the
run, which pins the new values). To turn the feature off for new plans, remove the key. Details: `docs/architecture.md`, AB-PAR-0.

**You delete the scratch directories; the bridge never does**, not even after a passed check. A check can hand work to
Docker or `systemd-run`, which runs outside everything the gate can see, so the gate cannot prove that nothing uses the
directory any more. Each check leaves one `c-…` directory, and `STATE/run/hostexec.log` has a `"job":"scratch"` line with its
name and `kept` plus the reason (`outside_work_not_ruled_out` after exit code 0, `check_not_passed`, `directory_replaced`);
an `allocated` line without a `kept` line means the gate died during the check. Kept directories use up the space the next
check needs: when it runs short, checks end with `resource_wait` instead of filling the disk. To clean up:

1. Make sure no run is active, and that no container (`docker ps`) or user unit (`systemctl --user list-units`) started by a
   check is still working. After a reboot only containers and units that start by themselves are left to look at.
2. Delete the directories by name, for example `rm -rf --one-file-system /var/tmp/ab-check/c-0123456789ab`. Keep the root.

**Optional, off by default: pin the GitHub repository id.** A repository name can be renamed or taken over by another
repository; its numeric id cannot. With `"repo_identity": true` at the top level of `gateway.json` (restart the gateway), each
host plan shows the id and current name of every repository, read with your `gh` login (GET only), and the gateway reads them
again just before it uses your approval. Another id, a rename, a changed origin or a new commit on main voids the approval and
you get a new plan; if GitHub cannot be read, nothing starts and the approval stays valid for a retry within its 30 minutes. On
a busy repository expect to approve again when main moves. You do not reinstall the workflow, and approvals already given keep
working while the key is off. Runs are still one at a time. With the key on, the effective git settings of each run worktree are
checked before submission too, so a repository with a `remote.pushDefault` other than `origin`, `remote.origin.push`,
`push.default=matching` or its own `core.sshCommand` is refused. This does not fence the later push itself. Details:
`docs/architecture.md`, AB-PAR-2A and AB-PAR-2C.

Then restart the sandbox (it pins the new workspace's `.codex`/`.agents` and mounts the gate's directory), run
`sh deploy/setup.sh` (installs `claude_host_executor` and its five effort variants), install the workflow script again
(`PUT /workflows/review_loop`, see `README.vi.md`), and restart the tunnel; refresh the ChatGPT connection because the
tool schema changed (`deliver`, `repo`, `ref`). Keep `"write": false` until you have read this section; turning it on
is your decision. Each run creates, for every repository, `~/Documents/chalicelab-runs/<chain>/<repo>/`, a worktree on
`agent/<run id>`.

**Level `merge`** has its own section: [The Merge button](#the-merge-button-delivery-level-merge-stage-4).

**Turning on level `pr`:** edit `"max_deliver": "pr"` for that workspace in `gateway.json` yourself. It takes
effect at the next call; no restart is needed. An agent never does this. From then on every new run of the workspace
gets level `pr`
unless it asks for `branch`; the approval message prints the level ("Mức giao: …") before you press the button, and a
continuation keeps the level of its first run. On a public repository a push publishes whatever the executor committed.
To turn it back, set `"branch"`: a run that was already approved keeps its level, and a chain of level `pr` can then no
longer be continued. An unknown value makes every start on that workspace refused; a file that is not valid
JSON makes every tool that reads it answer with an internal error. With either, the gateway does not start again until
you repair the file.

Commands at the machine:

| Command | What it does |
|---|---|
| `python -m agent_bridge.gateway finish <run id>` | Shows the closing table of a host run (finalizes it first if nobody has) and records that you have seen it, which unblocks the next host run. It asks CAO first: a run CAO reports stopped, or does not have (CAO restarted), is finalized. Refused while CAO still reports the run running within its running window (submit + 8,700 s): cancel it from ChatGPT or wait. An unreadable book row: says to move the file out |
| `python -m agent_bridge.gateway clean <run id>` / `clean --all` | Removes the run's worktrees and `agent/` branches, the gate's private folder for that run (`STATE/run/hostexec/<run id>.d`) and its command ledger (`STATE/run/commands/<run id>.json`); asks before deleting an unmerged branch (type `xoa`), never offers to delete a pushed one; lists, but does not touch, the run's entry in `~/.claude.json` and `~/.claude/projects/`. `clean --all` also lists folders in `~/Documents/chalicelab-runs/` that have no book row (the bridge failed between creating the worktree and writing the row) with the two git commands to remove them by hand; it deletes nothing there |
| `python -m agent_bridge.gateway screen <run id> <step>` | Reads an executor step's screen at the machine (no gateway tool returns it) |

**Rolling back from stage 3 to stage 2** (host mode stays): stage 2 cannot read the run-book rows that stage 3 writes.
One such row left in `gateway/runs/` makes it refuse every host run, `finish` exits with an error for that run and
`clean` does not clean it.

1. Make sure no host run is running (cancel it from ChatGPT or wait).
2. While the new code is still there, `finish` every run and then clean, with the loop and the `clean --all` below.
3. Move the rows that stage 3 wrote to a directory you keep. Stage 2 forgets those runs: a branch that `clean --all`
   kept is then yours to delete, and their chains cannot be continued. Rows of stage 2 and of `box` runs stay:

   ```bash
   book="${BRIDGE_STATE:-$HOME/.local/share/chalicelab-agent-bridge}/gateway"
   mkdir -p "$book/runs-stage3"
   grep -lE '^  "remote_refs_before": \{' "$book"/runs/*.json | xargs -r -d '\n' mv -t "$book/runs-stage3/"
   ```
4. In `gateway.json`, leave one repository in every host workspace, and point `primary` at it (or drop the key): with
   more, the stage 2 gateway does not start. In `workspaces/<name>/review/` of the state directory, delete the review
   copies of the repositories you dropped (`<repo>/`, `<repo>.diff`, `<repo>.commits`): stage 2 does not remove them, and
   its reviewer would read them.
5. Check out the stage 2 commit (`d9a1436`), restart the sandbox and the tunnel, and install that commit's workflow
   script (`PUT /workflows/review_loop`). The units and the profiles are the same in both stages. Then `clean --all` once
   more: it names any row that stage 2 cannot read ("dòng sổ không đọc được"); move that file out too.

**Rolling back host mode entirely:** make sure no host run is running (cancel it from ChatGPT or wait), remove the host
workspace from `gateway.json` and restart the tunnel. While the new code is still there, finalize every host run: a
dead, unfinalized run is only finalized by the next `start_workflow` (there will be none) or by `finish`, and
`clean --all` skips unfinalized runs silently (`finish` on a `box` run only says there is no such host run). Re-run the
loop until no `finish` refuses; for a run CAO still reports running, cancel it from ChatGPT or wait out its window:

```bash
for f in "${BRIDGE_STATE:-$HOME/.local/share/chalicelab-agent-bridge}"/gateway/runs/*.json; do
  python -m agent_bridge.gateway finish "$(basename "$f" .json)"; done
python -m agent_bridge.gateway clean --all
```

Then `python3 deploy/hostexec_units.py uninstall` (disables the socket, stops every `agent-bridge-exec@*.service`
still running, checks the list is empty, removes the unit files); remove `claude_host_executor` and its five
`claude_host_executor_<effort>` variants inside the sandbox (the old `setup.sh` does not know these names):

```bash
python3 deploy/box.py run -- sh -c 'for f in "$HOME"/.aws/cli-agent-orchestrator/agent-store/claude_host_executor*.md; do
  [ -e "$f" ] && cao profile remove "$(basename "$f" .md)" --yes; done'
```

Check out the previous commit (not `git checkout main -- deploy src`, which leaves new files
such as `hostexec.py` behind), restart the sandbox, run `setup.sh` and install the old workflow script. Not undone by
these steps: the run directory's project entry in `~/.claude.json`, `~/.claude/projects/<run dir>`, memory files the
executor changed, and anything it did on the cluster or on GitHub.

### The Merge button (delivery level `merge`, stage 4)

At level `merge` the run does what a `pr` run does, and its instructions require one more thing: push the branch and
open one pull request into `main` for each repository it changed. The run never merges. After the run is `approved`
and closed, the approver watches those pull requests and sends a Telegram message with two buttons, **Gộp** (Merge)
and **Không gộp** (Do not merge), for each pull request where every rule holds. The bridge merges nothing without a
press. A press checks every rule again (configuration, run book and GitHub) and merges only the reviewed commit, as a
merge commit. The limits of this are in `docs/threat-model.md`. On a real machine one pull request (one
documentation file) has been merged with the button so far, on 25/12/2026; the rest is covered by tests with a fake
GitHub and a fake Telegram.

The only code review the button relies on is the one inside the run: the reviewer (Codex) read the commit that would be
merged and approved it. The bridge asks for no second review on GitHub and does not read reviews or comments left there.
Read them yourself before you press if other people or tools review your pull requests.

It needs: Telegram enrolled and the approver running (`tunnel.py up gateway`), and `gh` signed in on the machine at
`/usr/bin/gh`.

**Turning it on.** You edit `gateway.json` yourself; an agent never does. Set `"max_deliver": "merge"` on the
workspace and give each repository that may have a button a `merge` block with exactly two keys:

```json
"max_deliver": "merge",
"repos": {"example-repo": {"source": "/home/<you>/Documents/example-repo",
                           "merge": {"never": ["deploy/*", "*.sql"], "ci": true}}}
```

- `never` (required, may be `[]`): path patterns the button may not merge. A pattern is compared with the whole path
  from the root of the repository, and also forbids everything below the path it matches: `deploy` forbids all of the
  top-level directory `deploy` (`deploy/*` works too). For a directory further down write the full path (`src/orders`)
  or `*/orders`. `*` also matches `/`. Matching is case sensitive and covers the old name of a renamed file. At most
  100 patterns; a pattern may not be empty, have surrounding spaces, start with `/` or `./`, or end with `/`.
- `.github/*` is always refused, without being listed.
- `ci` (required): `true` means a pull request with no check run at all gets no button. `false` means having no check is
  fine; a check that exists and failed or is still running blocks all the same.
- A workspace at `merge` needs at least one repository with a `merge` block. Repositories without one still get a pull
  request; you merge it on GitHub.
- A broken block is an error at any level: starts on the workspace are refused, no button works, and the gateway does
  not start again until it is repaired. If the file becomes invalid while the gateway runs, the buttons stop and no
  message tells you; pressing an old button merges nothing.

A change to the file takes effect at the next look or press, without a restart. The approval message of a run at level
`merge` names the repositories with a button and those without.

**Why no button came.** The bridge looks at each pull request about once a minute, and every ten minutes once there is
nothing new to tell. When a reason has stood continuously for the time below, you get one Telegram message about it,
once per run, reason, commit and pull request. A continuation run on the same commit is told again, and `unreadable` can
be told again after a press whose result was not known. The same codes are in `result.merge.<repo>.waiting_for`.

| Code | What it means | Told after |
|---|---|---|
| `needs_ack` | The run left something you must look at first, with `finish <run id>` on the machine | at once |
| `unreadable` | GitHub could not be read completely (a failed or unexpected answer) | 30 minutes |
| `no_pr` | No open pull request from the run's branch | 10 minutes |
| `pr_shape` | More than one open pull request, a draft, not into `main`, not the run's branch, from a fork, or auto-merge is on | at once |
| `head_moved` | The head of the pull request, the branch head when the run closed and the commit the reviewer approved are not the same | at once |
| `forbidden_path` | It changes a file the button may not merge | at once |
| `files_incomplete` | Not all changed files could be listed (for example more than 100 files) | at once |
| `conflict` | Conflict with `main` | at once |
| `not_mergeable` | GitHub has not said the pull request can be merged | 10 minutes |
| `ci_failed` | A check or commit status on the pull request failed | at once |
| `ci_pending` | Checks are still running | 60 minutes |
| `ci_missing` | The repository is declared `"ci": true` and no check ran | 10 minutes |
| `market_open` | Trading hours, for the trading repository | not told |

**What the bridge writes to GitHub.** One thing, with your `gh` sign-in: the merge of one pull request at one commit,
after your press. Every other call is a read.

**Trading hours are written in code for one repository name.** A repository whose GitHub name is `chalicelab-trading`
is not merged on Monday to Friday from 08:45 to 11:30 and from 12:45 to 14:45 Vietnam time (the sessions plus
15 minutes before each). Holidays are not known, so they are blocked like any weekday. The name is read from `origin`
of the checkout in `source`; changing the hours or the name means changing `src/agent_bridge/merge.py`.

**The buttons.**

- **Gộp**: the bridge answers that it is checking, checks everything again and merges. The next message says it was
  merged (with the reviewed and the merge commit), or why not. After a refusal by a rule or by GitHub the buttons are
  removed and new ones are sent when the rules hold again.
- When GitHub does not say whether it merged, the message says so and the bridge looks again for as long as it watches
  that pull request; it then tells you that it was merged or that it was not. If GitHub still cannot be read 30 minutes
  after the press, you are told once that it is not known yet. If you were told that it was not merged and GitHub
  finishes that merge later, you are told that it was merged, unless you pressed **Không gộp** in the meantime.
- The buttons are removed only after the message with the result was sent. When it cannot be sent (three tries), they
  stay. Pressing again is a new press: when the pull request is already merged or declined, or an earlier press has no
  result yet, you are only told so; otherwise it is checked again and merged if every rule holds.
- The press is for the pull request number in the message. When another pull request from the same branch and commit has
  taken its place and the bridge has not seen that yet, nothing is merged. Once the bridge has seen it, the new one gets
  its own message when every rule holds, and an old button that is still there acts for it too: the same commit, into
  `main`.
- **Không gộp**: no more button for this commit. The pull request stays open. A new commit gets a new button.
- A press of **Gộp** is started only within two minutes of the last moment the bridge knew that no press was waiting.
  Later than that (approver off, machine asleep or offline, or still busy with an earlier press) it is not executed and
  you are asked to press again; when the pull request is already merged or declined, or an earlier press has no result
  yet, the answer says that instead. Late presses of **Không gộp** and of the plan buttons still count.
- A button is for one commit. It does nothing while the latest run of the same work has not ended `approved` (still
  running, or ended another way), or after that run changed the commit. When a later run was approved with the same
  commit, the old button, if it is still there, works again: a press checks every rule again.
- A pull request is watched for 7 days after the latest run of the same work is closed. After that the old button does
  nothing.
- A press answered with "the button no longer works" removes the buttons. When the cause ends (you repair the
  configuration, or a later run is approved with the same commit), a new button is sent when the rules hold.
- A pull request you merge or close on GitHub yourself is recorded without a message, except a merge after a press of
  **Gộp** for that commit was started and did not merge it: then you are told that it was merged. When one that was
  closed without merging is open again at the same commit (reopened, or a new pull request), the bridge sees it within
  about ten minutes and applies the same rules; pressing the old button of a reopened one does too.
- Merging while another run is in progress is allowed; a level `branch` run sharing that repository may then report
  that the refs on origin changed.

**Continuing after failing CI.** When a button is withheld for `ci_failed`, `get_workflow_result` of that run
carries `merge_note`. Tell ChatGPT how to handle it; it calls `start_workflow` with only `workspace`, `continue_run` and
`answer`. This is a new plan that you approve, and the approval message says the question comes from the bridge. The run
works on the same branch and pull request. It is refused when the pull request is already merged or closed, when GitHub
cannot be read just then, when a later run of the same work was approved, or when the workspace no longer allows the
level.

**Turning it off and going back.** Set `max_deliver` back to `"pr"`: no button of that workspace works any more, the
ones already sent included, and chains of level `merge` can no longer be continued. To drop one repository only, remove
its `merge` key; if it was the only one, set `max_deliver` back to `"pr"` as well. Otherwise the configuration is
invalid, the same as a broken block: no new run, no button works, and the gateway does not start again until it is
fixed.
Before checking out code older than stage 4 (`6dc8078` or earlier), with no host run in progress: set `max_deliver`
back to `"pr"` in every workspace, because older code refuses `"merge"` and its gateway does not start. Run `finish`
on the runs of level `merge`, or the older code will ask for it (to it, their pushed branch is an unexpected change on
origin). Then restart the sandbox and the tunnel and install that commit's profiles (`sh deploy/setup.sh`) and workflow
script. Older code ignores the `merge` blocks and does not answer the merge buttons.
Going back only to `c2fa788` (stage 4 that waited for a Codex review on GitHub) needs none of this, but it does not read
the pull request records written since: a commit you answered **Không gộp** for can get a button again.

## Status

Measured on the author's machine, 8–9 December 2026 (Claude Code 2.1.332, CAO 2.6.0, ChatGPT Business).
Approval through Telegram buttons, one approval per run, the longest-run ceiling and the stop-and-ask
continuation (stage 1, December 2026) are covered by tests with a fake Telegram, and have run on the real Telegram since
13 December 2026. What was seen on ChatGPT, including the refusal to pass on a code on 11 December 2026, is recorded
in `docs/evidence/2026-12-10-stage1-acceptance.md`. Stage 1 covers the sandboxed `box` workspaces only. Stage 2 (host mode, one repository) is covered by
tests, by measurements taken before the code was written (`docs/evidence/2026-12-14-stage2-measurements.md`) and by real
runs from 15 December 2026 on, including one at level `pr` on 19 December in which Claude Code's `auto` mode let an
unattended `git push`, `gh pr create` and `gh issue comment` through
(`docs/evidence/2026-12-14-stage2-acceptance.md`). Stage 3 (1–8 repositories in one run) is covered by tests and by
measurements (`docs/evidence/2026-12-22-stage3-measurements.md`) and by real runs on two and on eight repositories
(`docs/evidence/2026-12-22-stage3-acceptance.md`). Stage 4 (level `merge` and the Merge button) is covered by tests and
by real runs on 25 December 2026, three of them merged with the button
(`docs/evidence/2026-12-24-stage4-acceptance.md`).
The GitHub calls that look for merged pull requests and read CI were run read-only against real GitHub on 23 December
2026; an open pull request with auto-merge enabled and a check still running were not seen there. What follows was
measured before stage 1:

- ChatGPT.com reached the gateway through the tunnel, asked the reviewer a question, and started three
  workflow runs on a throwaway repository. Each run needed the human approval, finished as `approved`, and
  was afterwards re-checked independently (mutation tests, and for one run a reference implementation
  compared on 40,000 random inputs).
- An earlier version of the workflow script exercised change-request rounds and the max-rounds stop with
  real agents. The current version's escalation branches are covered by tests only.
- Not measured: closing the browser tab in the middle of a run (the audit log only shows that ChatGPT made
  no calls while the runs were in progress).
- Fixed on 9 December, verified in a probe sandbox but not yet by a full run: Claude Code drew on the
  terminal's alternate screen, so step transcripts were empty and long answers lost their beginning.

Known limits: after the gateway restarts, ChatGPT's connection to it must be refreshed to see the tools (see
`docs/tunnel-setup.md`); one workflow at a time; `ask_agent` can only reach Codex; token or cost budgets cannot be
metered when the agents run on subscriptions through a terminal, so the only caps are the number of rounds
and the per-step timeout.

## Requirements

- Linux with unprivileged user namespaces (bubblewrap) and Landlock ABI 4 or newer; the wrappers refuse to
  start on a kernel without it. Only x86-64 was used.
- `bwrap`, `socat`, `uv`, `git`, `curl`. `deploy/setup.sh` fetches tmux with `apt-get download`, so as
  written it expects Debian or Ubuntu. Nothing is installed system-wide and nothing needs sudo.
- Claude Code with a token from `claude setup-token`, and the Codex CLI signed in with ChatGPT. The project
  uses each CLI's own supported sign-in and no reverse-engineered authentication. Whether your plan allows
  this kind of use is yours to check.
- For the ChatGPT side: a workspace where custom MCP connectors with write actions and the Secure MCP
  Tunnel are available. Only ChatGPT Business was tested. Everything up to the gateway works without it.

## Quick start

```bash
sh deploy/setup.sh            # tmux and CAO into your user directory, sandbox config, the two agent profiles
# the box's Codex is pinned to 0.155.1 (CAO 2.6.0 was only tested with it); copy it once:
# mkdir -p ~/.local/share/chalicelab-agent-bridge/codex && cp -a ~/.codex/packages/standalone/releases/0.155.1-x86_64-unknown-linux-musl ~/.local/share/chalicelab-agent-bridge/codex/
python3 deploy/box.py up      # run cao-server in the sandbox (foreground); stop: python3 deploy/box.py down
uv run pytest -q              # 1 skipped while the gateway runs; the boundary tests run against the real sandbox
```

Put a repository in `~/.local/share/chalicelab-agent-bridge/workspaces/<name>`, restart the sandbox, then
allow it in the gateway (without this file the gateway refuses everything; leave out `"write"` for a
read-only workspace):

```bash
cat > ~/.local/share/chalicelab-agent-bridge/gateway.json <<'JSON'
{"workspaces": {"<name>": {"write": true, "check_cmd": "python3 -B -m unittest -q", "step_timeout": 900}}}
JSON
uv run python -m agent_bridge.gateway              # speak MCP over stdio, for a local MCP client
uv run python -m agent_bridge.gateway telegram-enroll  # once: enrol your own Telegram bot for the buttons (below)
uv run python -m agent_bridge.gateway pending      # plans waiting for a human
uv run python -m agent_bridge.gateway approve <plan_ref>   # approve at the terminal instead of in Telegram
uv run python -m agent_bridge.gateway policy-preview <plan_ref> <grant.json>  # read-only: is this plan inside the scope of that grant? approves and starts nothing (docs/architecture.md)
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log
```

### Registering a workspace from ChatGPT

`register_workspace(name, repository, ref, profile)` lets ChatGPT *ask* for a new workspace; nothing is created
until you approve it. ChatGPT gives a new name, `owner/name` on github.com, a branch name and the name of a profile. It
cannot give a path, a command or a URL. Everything else comes from the profiles you write in `gateway.json`. Without
`register_profiles` registration is off; a wrong or unknown key stops the gateway from starting.

```json
{"workspaces": {},
 "register_profiles": {
   "sandbox":       {"mode": "box", "write": true, "check_cmd": "", "step_timeout": 900},
   "host-checkout": {"mode": "host", "source": "checkout", "write": true, "max_deliver": "branch"},
   "host-clone":    {"mode": "host", "source": "clone", "write": true, "max_deliver": "pr", "max_rounds": 2,
                     "check_cmd": "", "check_timeout": 300, "step_timeout": 900}}}
```

| Profile | Where the repository comes from | Branch | What a run starts from |
|---|---|---|---|
| `box` | A new one-branch clone in `STATE/workspaces/<name>`, with its remote removed | any | The clone, created at the approved commit. It never updates by itself |
| `host`, `source: checkout` | Your existing main checkout `~/Documents/<repo>`. It must be a real directory, not a worktree or a symlink, and its `origin` must be that repository | `main` only | `origin/main`, fetched at each run |
| `host`, `source: clone` | A new clone in `~/Documents/chalicelab-managed/<name>/<repo>` | `main` only | `origin/main`, fetched at each run |

`write` defaults to `false` (read only), `max_deliver` to `branch`. Level `merge` is not available here: the Merge button
needs an entry you write yourself.

1. ChatGPT calls the tool. The server reads the branch's current commit and sends you a plan (Telegram buttons, or
   `approve <plan_ref>` at the terminal) with the repository, branch, commit, profile and its settings.
2. After you approve, ChatGPT calls the tool again with the same arguments within 30 minutes. Only then is the workspace
   created. One approval creates one workspace. If the branch or the profile changed, nothing is created and you get a
   new plan. If creating it fails, what was made is removed and a new approval is needed.
3. **Restart the sandbox** (`python3 deploy/box.py down`, then `up`) while no run is active. Until then the workspace
   shows `readiness: restart_required` in `list_workspaces` and `get_workspace_status`, and `start_workflow` and
   `ask_agent` refuse it.

**Approving a `host` profile lets an agent run with your account on that repository**, and Claude Code loads the
repository's `CLAUDE.md` and `.claude/` settings, hooks included. Approve only repositories you trust.

Limits:

- There is no tool to remove a registered workspace, only to [disable or change
  it](#disabling-and-changing-a-registered-workspace). Your own entry in `gateway.json` with the same name always wins.
  Changing a profile later does not change workspaces already registered; `update_workspace` with that profile does.
- One repository per registration. For several, write the entry yourself.
- Repositories are read over HTTPS with the machine's own git login; only branches can be used, not tags or commits.
- Host profiles need the exec gate installed ([Setting up a host workspace](#setting-up-a-host-workspace)).
- `STATE` and `~/Documents` must be on the same file system for `source: clone`.
- If the machine stops at the very moment a clone is moved into place, its directory stays without a registry entry and
  that name is refused until you remove the directory by hand.
- After installing this version, restart the tunnel and the sandbox, and refresh the ChatGPT connection (two new tools).

The registry is `STATE/gateway/registry/workspaces.json`, separate from `gateway.json`, which the bridge never writes. If
it is damaged, the registered workspaces disappear from the list, `list_workspaces` says so, and nothing overwrites it.

### Disabling and changing a registered workspace

Both tools work only on workspaces added with `register_workspace`. Entries you wrote in `gateway.json` are refused.

`disable_workspace(name)` takes effect at once and needs no approval, because it only takes something away. New runs,
continuations and new `ask_agent` conversations are refused (`readiness: disabled`), and plans still waiting for that
workspace are dropped, approved or not. The checkout, its commits and the status, results and diffs of past runs stay
readable. A run that is already going continues, and you can still cancel it; follow-ups in an `ask_agent` conversation
that is already open also still work.

`update_workspace(name, ref="", profile="", enable=false)` asks for a change. Empty means "keep"; without `enable: true` a
disabled workspace stays disabled.

| Change | Allowed? |
|---|---|
| Turn on again | Yes. The files are not touched. No sandbox restart if the running sandbox had already loaded the workspace |
| Another profile, or the same one after you edited it, with the same `mode` and `source` | Yes. Only the settings change |
| Another branch of a `box` workspace, or the newest commit of the same one | Yes, as a new clone; then restart the sandbox. Refused if the workspace ever had a run, or if its checkout has commits, branches, tags, a stash, worktrees, or modified, untracked or ignored files of its own. Register the branch under a new name instead |
| `box` to `host` or back, `checkout` to `clone` or back, a `host` branch other than `main`, another repository | No |

- **Only the Telegram button approves an update**; `approve <plan_ref>` at the terminal shows the plan and refuses. If the
  plan cannot be sent to Telegram, no plan is kept. Registration can still be approved either way.
- One approval makes one change, within 30 minutes. The plan is pinned to the exact target (repository, branch, commit,
  every setting) and to the revision of the whole registry, so registering or disabling *any* workspace in between makes it
  stale, and you get a new plan. Plans for runs made under the old settings are dropped when the change is made.
- A change of branch or profile is refused while any run is active, or when the orchestrator cannot be asked. Everything is
  checked again, with new runs and conversations held back, just before the change is written.
- A change of branch closes an open `ask_agent` conversation, but only one that has certainly finished: the orchestrator
  reports the turn completed, and that status was earned after the last message sent to it. A status left over from the
  turn before does not count, however old it is. Otherwise the change is refused and needs a new approval once the
  conversation has finished. If it never does (a send that failed midway, a message the agent never picked up, a turn
  that ended in an error), send a follow-up or start a new conversation, which closes the old one. A follow-up that
  arrives while the change is being written waits, and is then refused because the conversation is closed.
- While a registration or an update is downloading, `disable_workspace` is refused too: call it again.
- The old checkout is moved to `STATE/gateway/registry/retired/<name>-<id>`, never deleted; remove it by hand. If a step
  fails, the old checkout and the old registry entry are put back, and a new approval is needed.
- If the machine stops in the middle of a branch change, the workspace stays `unavailable`. To repair it with the gateway
  stopped: if `retired/` has the directory that the entry's `updating` key names, move it back to
  `STATE/workspaces/<name>` (move away what is there); then delete the `updating` key from the entry in `workspaces.json`.
- An older version of the bridge does not know the `disabled_at` key and would treat a disabled workspace as enabled.
- After installing this version, restart the tunnel and refresh the ChatGPT connection (two new tools).

### Approving in Telegram

1. Create a new bot with BotFather, **separate from any other bot you run**, so a leaked token does not take the
   other one with it.
2. Run `python -m agent_bridge.gateway telegram-enroll`. It asks for the token without echoing it and never
   prints it. It then asks Telegram for the bot's username and prints a one-time code and the link
   `https://t.me/<bot username>?start=<code>`.
3. Open that link in your own Telegram and press Start (or send the bot exactly `/start <code>`). The command
   ignores every other message, including a plain `/start`, and keeps waiting. It prints the name and numeric id
   of whoever sent the code: check it is you.
4. The bot sends that person a test message with a button "Đúng là tôi" ("That's me"). Only when you press it
   does the command save `gateway/telegram.json` (mode 600, in the state directory, which neither sandbox sees).
   If steps 3 and 4 take more than 5 minutes, nothing is saved.
5. `python3 deploy/tunnel.py up gateway` starts the approver next to the gateway, but only if that file exists
   when the tunnel starts; its log is `~/.local/share/chalicelab-agent-bridge/run/approver.log`.

The one-time code ties the enrolled account to the person at the terminal: someone who only knows the bot's
username cannot enrol. Whoever sees the terminal output while the command waits can, so enrol where nobody else
sees your screen. If the test message did not reach you, stop the command (Ctrl-C). Deleting `gateway/telegram.json` turns Telegram approval and the Merge button off; the approver then stops by itself
(within about a minute). To enrol again: stop the tunnel (`python3 deploy/tunnel.py down` or Ctrl-C), delete
`gateway/telegram.json`, run `telegram-enroll`, then start the tunnel again. The approver exits for good when that
file changes and the tunnel does not restart it, and enrolling while it polls the same bot makes Telegram refuse
one of the two; until the tunnel restarts, the buttons do not answer.

Approval (and the Merge button) is tied to the Telegram account, not to the phone. The approver checks only the user id and the chat id,
and Telegram sends the same two from every client, so any logged-in session of the enrolled account (phone,
Telegram Desktop, Telegram Web) can press Approve or Merge, and so can whoever takes the account over. Turn on Telegram's
two-step verification (cloud password), check Settings › Devices and end sessions you don't recognise, and don't
stay logged in on shared machines. A screen lock or an app passcode protects one device, not the other sessions.

To let ChatGPT choose models, reasoning efforts or a longer step timeout, add them to the same file. Without
`run_options` nothing can be chosen; without `step_timeout_max` a run can only shorten its step timeout
(down to 120 seconds). `sh deploy/setup.sh` installs one profile per reasoning effort
(`claude_executor_<effort>`, `codex_reviewer_<effort>`). Neither CLI refuses a wrong model or effort, so check
every value first: `python3 deploy/check_options.py` reads the reviewer's model catalogue and the executor's
start-up banner, without sending a prompt (so it does not prove your subscription can call the model).

```json
{"workspaces": {"<name>": {"write": true, "check_cmd": "…", "step_timeout": 900, "step_timeout_max": 1800}},
 "run_options": {"executor": {"models": ["sonnet", "opus"], "efforts": ["medium", "high"]},
                 "reviewer": {"models": ["gpt-6-astra"], "efforts": ["medium", "high", "xhigh"]}}}
```

Installing the workflow script, running a workflow without ChatGPT, keeping the services alive with
`systemd-run --user`, and a troubleshooting table are in [`README.vi.md`](README.vi.md). Connecting ChatGPT
(`python3 deploy/tunnel.py up gateway`) is in [`docs/tunnel-setup.md`](docs/tunnel-setup.md).

## Repository layout

| Path | What it is |
|---|---|
| `src/agent_bridge/gateway.py` | The MCP gateway: 15 tools, audit log, the human commands (`pending`, `approve`, `telegram-enroll`, and for host runs `finish`, `clean`, `screen`) |
| `src/agent_bridge/registry.py` | Workspaces registered through MCP: argument checks, profiles, the registry file, and creating a workspace with rollback |
| `src/agent_bridge/telegram.py` | Sends a waiting plan to your Telegram bot with the Approve and Deny buttons; the one-time `telegram-enroll` |
| `src/agent_bridge/approver.py` | Receives the button presses (long polling, enrolled account only): approves or denies through the same function as the terminal command, handles the Merge buttons, and watches the pull requests of level `merge` |
| `src/agent_bridge/merge.py` | The Merge button: the rules, reading a pull request, the only two GitHub writes, and the record of each button |
| `src/agent_bridge/identity.py` | Optional GitHub repository id pinned into each host plan (`repo_identity`) |
| `src/agent_bridge/scratch.py` | Optional private disk scratch and free-space check before each host check command (`check_scratch`) |
| `src/agent_bridge/admission.py` | The reservation ledger and queue for running several workflows at once. Not connected yet: the gateway still runs one workflow at a time |
| `src/agent_bridge/hostexec.py` | The exec gate for host workspaces: four fixed jobs (`claude`, `snapshot`, `check`, `finish`) behind a `systemd --user` socket |
| `src/agent_bridge/rundir.py`, `src/agent_bridge/finalize.py` | Run directories and worktrees in the real repository, the review copy, and finalizing and cleaning a host run |
| `src/agent_bridge/ledger.py` | The command ledger of a host run: the executor's tool calls, taken from its own session transcript, with secrets masked |
| `deploy/hostexec_units.py`, `deploy/systemd/` | Install, remove and inspect the gate's units |
| `src/agent_bridge/runs.py` | The plan files waiting for approval and the run book, both under the gateway's state directory |
| `src/agent_bridge/cao.py` | HTTP client for CAO over a unix socket |
| `src/agent_bridge/redact.py` | Secret redaction for everything returned to the caller |
| `deploy/box.py`, `deploy/box/` | The sandbox: bubblewrap setup, egress proxy, Landlock wrapper, agent wrappers, profiles |
| `deploy/box/workflows/review_loop.py` | The bounded implement-and-review loop that CAO runs |
| `deploy/tunnel.py` | A second sandbox for OpenAI's `tunnel-client`; `up gateway` also starts the gateway and, when enrolled, the approver, both outside that sandbox |
| `tests/` | Unit tests and boundary tests against the real sandbox |
| `docs/` | Architecture, threat model, CAO integration notes, measured results, research notes |

## Documentation

The documents under `docs/` are the working notes of the build and are written in **Vietnamese** (the
research notes under `docs/research/` are in English). Suggested order: `docs/poc-results.md` (what was
measured, including a list of earlier claims that turned out wrong) → `docs/architecture.md` →
`docs/cao-integration.md` → `docs/threat-model.md` → `docs/implementation-plan.md`.

## License

Apache-2.0. See [`LICENSE`](LICENSE).

## Acknowledgements and disclaimer

This project builds on [AWS CLI Agent Orchestrator](https://github.com/awslabs/cli-agent-orchestrator)
(Apache-2.0), which it installs unmodified at a pinned commit. It is not affiliated with or endorsed by
AWS, OpenAI or Anthropic. Claude Code, Codex and ChatGPT are products of their respective owners.
