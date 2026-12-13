# chalicelab-agent-bridge

Give a coding task to ChatGPT.com and have it carried out on your own machine: **Claude Code implements,
Codex reviews independently**, inside a sandbox, with a human approving every run. The orchestration is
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
    participant GW as Gateway (MCP, 11 tools)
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
   `VERDICT` line and a counter. After an approval the script runs the workspace's check command itself and
   compares `HEAD` with the commit the reviewer saw.
7. **ChatGPT reads the outcome** through read-only tools: status, result, per-step conversation, git diff,
   files, and the execution evidence (exit code of the check command, verdict and commit of each round,
   outbound connections made during the run).

A run ends in exactly one of: `approved`, `escalated:max_rounds`, `escalated:stalled` (two rounds without a
new commit), `escalated:no_verdict`, `escalated:check_failed`, `escalated:head_moved`,
`escalated:step_timeout` (one step ran out of time; CAO does not close its terminal on a 504, so the script closes it at once and records `terminal_closed`), `escalated:needs_input` (the executor stopped to ask you
a question).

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

## Architecture

```
ChatGPT.com
   │  Secure MCP Tunnel: tunnel-client dials OUT to api.openai.com:443, no inbound port
   ▼
MCP gateway (outside the sandbox, same machine)
   │  11 tools · workspace and permission checks · secret redaction · audit log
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
| Strategic controller, only chat interface | ChatGPT.com | Call the 11 gateway tools. Nothing else. None of them approves a plan. |
| Executor | Claude Code | Read and write one workspace, run commands there. Never runs with `--dangerously-skip-permissions`; the wrapper refuses that flag. |
| Independent verifier | Codex | Read the workspace and run read-only commands. Cannot write the repository. |
| Runtime | AWS CAO | Sessions, the workflow ledger, plan approval. Installed at a pinned commit, not forked. |
| Approver | A human, with a button in their own Telegram bot or at the machine | Approve each plan; push, merge and deploy are never automated. |

### The tools ChatGPT gets

| Tool | Writes? | What it does |
|---|---|---|
| `list_workspaces` | no | Workspaces on the gateway's allow-list, each with its step-timeout range and its open question (if a run stopped to ask one), and the models and efforts a run may choose (`run_options`) |
| `start_workflow` | yes | Start the fixed implement-and-review loop; may return `approval_required`. Optional `executor_model`, `executor_effort`, `reviewer_model`, `reviewer_effort`, `step_timeout_seconds`; the reply says what was chosen and the longest the run can take. With `continue_run` and `answer` it continues a run that stopped to ask a question |
| `get_workflow_status`, `get_workflow_result` | no | State, verdicts, final result of a run; `needs_input` when it stopped to ask, and for a timed-out step `screen_tail` (the last lines of its screen, read live from the step's still-open terminal with `screen_captured_at`, else from its saved transcript) |
| `get_agent_conversation` | no | What an agent wrote in a step (for a timed-out step with no transcript yet, its live screen), or in an `ask_agent` conversation (paginated) |
| `cancel_workflow` | yes | Stop a running workflow |
| `get_git_diff`, `read_workspace_file` | no | Read the repository, in a sandbox that sees only that workspace |
| `get_execution_evidence` | no | Check-command exit code, verdict and commit per round, outbound connections |
| `ask_agent`, `send_agent_message` | yes | Ask the read-only reviewer a question about a workspace |

Deliberately **not** exposed: arbitrary commands, arbitrary directories, raw process or terminal control,
installing profiles or workflows, approving a plan (only a human approves, in Telegram or at the terminal),
and CAO's own operations MCP server.

## Security model

The agents read untrusted text all day (source code, READMEs, issues, test logs), so the design assumes an
agent can be steered by what it reads. What stands between that agent and the rest of the machine:

- **A real sandbox, not a worktree.** bubblewrap gives CAO and both agents their own HOME, PID namespace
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
approved with four `.pyc` files in the commit. A human still reads the diff before anything is pushed.

## Status

Measured on the author's machine, 8–9 December 2026 (Claude Code 2.1.332, CAO 2.6.0, ChatGPT Business).
Approval through Telegram buttons, one approval per run, the longest-run ceiling and the stop-and-ask
continuation (stage 1, December 2026) are covered by tests, with a fake Telegram; nothing has called the real
Telegram yet. What was seen on ChatGPT, including the refusal to pass on a code on 11 December 2026, is recorded
in `docs/evidence/2026-12-10-stage1-acceptance.md`. Stage 1 covers the sandboxed `box` workspaces only. What
follows was measured before it:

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
python3 deploy/box.py up      # run cao-server in the sandbox (foreground); stop: python3 deploy/box.py down
uv run pytest -q              # 321 tests (1 skipped while the gateway runs); the boundary tests run against the real sandbox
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
tail ~/.local/share/chalicelab-agent-bridge/gateway/audit.log
```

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
sees your screen. If the test message did not reach you, stop the command (Ctrl-C). Deleting `gateway/telegram.json` turns Telegram approval off; the approver then stops by itself (within
about a minute). To enrol again: stop the tunnel (`python3 deploy/tunnel.py down` or Ctrl-C), delete
`gateway/telegram.json`, run `telegram-enroll`, then start the tunnel again. The approver exits for good when that
file changes and the tunnel does not restart it, and enrolling while it polls the same bot makes Telegram refuse
one of the two; until the tunnel restarts, the buttons do not answer.

Approval is tied to the Telegram account, not to the phone. The approver checks only the user id and the chat id,
and Telegram sends the same two from every client, so any logged-in session of the enrolled account (phone,
Telegram Desktop, Telegram Web) can press Approve, and so can whoever takes the account over. Turn on Telegram's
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
| `src/agent_bridge/gateway.py` | The MCP gateway: 11 tools, audit log, the human commands (`pending`, `approve`, `telegram-enroll`) |
| `src/agent_bridge/telegram.py` | Sends a waiting plan to your Telegram bot with the Approve and Deny buttons; the one-time `telegram-enroll` |
| `src/agent_bridge/approver.py` | Receives the button presses (long polling, enrolled account only) and approves or denies through the same function as the terminal command |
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
