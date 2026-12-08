# Claude Code authentication for automation, subscription policy and billing for headless use, and what the Agent SDK adds over the CLI

Verified on 2026-12-08

How to read this file:

- "Quote" blocks are verbatim text from a page fetched on 2026-12-08 (or from the installed software).
- "Observed" means read from software on this machine, not from documentation: Claude Code CLI 2.1.332 (installed), and `claude-agent-sdk` 0.2.190 with its bundled CLI 2.1.337, installed into a throwaway virtualenv. No prompt was sent to any model.
- "Press-reported" means the claim rests on news coverage, not on an Anthropic page.
- Confidence per answer: high = quoted from an official page fetched today or observed on the software; medium = official but indirect; low = press/community; unverified = could not confirm.

Sources fetched today (all official unless marked):

| Short name | URL | Date shown on page |
|---|---|---|
| Auth | https://code.claude.com/docs/en/authentication | none |
| Legal | https://code.claude.com/docs/en/legal-and-compliance | none |
| Headless | https://code.claude.com/docs/en/headless | none |
| Env vars | https://code.claude.com/docs/en/env-vars | none |
| Errors | https://code.claude.com/docs/en/errors | none |
| Troubleshoot | https://code.claude.com/docs/en/troubleshoot-install | none |
| Costs | https://code.claude.com/docs/en/costs | none |
| CLI ref | https://code.claude.com/docs/en/cli-reference | none |
| CC changelog | https://code.claude.com/docs/en/changelog | latest entry 2.1.339 |
| SDK overview | https://code.claude.com/docs/en/agent-sdk/overview | none |
| SDK quickstart | https://code.claude.com/docs/en/agent-sdk/quickstart | none |
| SDK Python ref | https://code.claude.com/docs/en/agent-sdk/python | none |
| SDK sessions | https://code.claude.com/docs/en/agent-sdk/sessions | none |
| SDK session storage | https://code.claude.com/docs/en/agent-sdk/session-storage | none |
| SDK permissions | https://code.claude.com/docs/en/agent-sdk/permissions | none |
| SDK streaming input | https://code.claude.com/docs/en/agent-sdk/streaming-vs-single-mode | none |
| SDK cost tracking | https://code.claude.com/docs/en/agent-sdk/cost-tracking | none |
| SDK features | https://code.claude.com/docs/en/agent-sdk/claude-code-features | none |
| SDK hosting | https://code.claude.com/docs/en/agent-sdk/hosting | none |
| SDK secure deployment | https://code.claude.com/docs/en/agent-sdk/secure-deployment | none |
| Sandbox docs | https://code.claude.com/docs/en/sandboxing , https://code.claude.com/docs/en/sandbox-environments | none |
| Help: SDK with plan | https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan | October 30, 2026 |
| Help: Claude Code with Pro/Max/Ultra | https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan | October 30, 2026 |
| Help: monthly API credits | https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans | "Updated over 3 weeks ago" |
| Help: usage credits | https://support.claude.com/en/articles/12429409-extra-usage-for-paid-claude-plans | "Updated over a month ago" |
| Platform: API credits | https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers | none |
| Changelog: API credits | https://claude.com/changelog/monthly-api-credits-max-team | Oct 7, 2026 |
| Consumer Terms | https://www.anthropic.com/legal/consumer-terms | Effective Oct 8, 2025 |
| Usage Policy | https://www.anthropic.com/legal/aup | Effective Nov 12, 2026 |
| PyPI | https://pypi.org/project/claude-agent-sdk/ | 0.2.190 uploaded 2026-12-04 |
| SDK repo | https://github.com/anthropics/claude-agent-sdk-python | CHANGELOG on `main` stops at 0.2.178 |
| Press: The Register 2026-02-20 | https://www.theregister.com/software/2026/02/20/anthropic-clarifies-ban-on-third-party-tool-access-to-claude/5014546 | 20 Feb 2026 |
| Press: VentureBeat 2026-05-13 | https://venturebeat.com/ai/anthropic-reinstates-openclaw-and-third-party-agent-usage-on-claude-subscriptions-with-a-catch/ | 13 May 2026 |
| Press: The Register 2026-05-14 | https://www.theregister.com/ai-ml/2026/05/14/anthropic-tosses-agents-into-the-api-billing-pool/5240748 | 14 May 2026 |

---

## 1. `claude setup-token` and `CLAUDE_CODE_OAUTH_TOKEN`

**Answer (confidence: high for purpose, lifetime and limits; medium for the exact scope, which is observed in the binary and not documented).**

What it is and what it is for (Auth, "Generate a long-lived token"):

> For CI pipelines, scripts, or other environments where interactive browser login isn't available, generate a one-year OAuth token with `claude setup-token`

> The command opens the same browser authorization flow as `/login`, and the token prints to the terminal after you approve access in the browser. It does not save the token anywhere; copy it and set it as the `CLAUDE_CODE_OAUTH_TOKEN` environment variable wherever you want to authenticate

> This token authenticates with your Claude subscription and requires a Pro, Max, Ultra, Team, or Enterprise plan. It can't establish Remote Control sessions or fetch claude.ai connectors. MCP servers you configure locally still work.

> Bare mode does not read `CLAUDE_CODE_OAUTH_TOKEN`. If your script passes `--bare`, authenticate with `ANTHROPIC_API_KEY` or an `apiKeyHelper` instead.

Env vars page, row `CLAUDE_CODE_OAUTH_TOKEN`:

> OAuth access token for claude.ai authentication. Alternative to `/login` for SDK and automated environments. Ignored in project and local settings. Takes precedence over keychain-stored credentials. Generate one with `claude setup-token`. Unless you run `/login`, Claude Code uses the token you set for the whole session. To replace an expired token, generate a new one and restart

Installed CLI (`claude setup-token --help`, observed):

> Set up a long-lived authentication token (requires Claude subscription)

Limits and behaviour:

- **Lifetime: one year, no refresh.** Docs say "one-year OAuth token". Observed in the bundled CLI 2.1.337 binary: the `setup-token` flow requests `expiresIn` = `31536000` seconds, and a credential built from `CLAUDE_CODE_OAUTH_TOKEN` is `{accessToken, refreshToken: null, expiresAt: null, scopes: ["user:inference"]}` unless `CLAUDE_CODE_OAUTH_SCOPES` overrides it. So nothing renews it; when it expires or is revoked the process keeps failing with 401.
- **Scope: inference only (observed, not documented).** The binary runs the `setup-token` flow with `inferenceOnly: true`. The documented consequences match: no Remote Control, no claude.ai connectors. The docs never name the scope.
- **No fallback after a 401** (Errors, "OAuth token revoked or expired"):

  > If you authenticate with the `CLAUDE_CODE_OAUTH_TOKEN` environment variable, Claude Code keeps sending the value you set after a request fails with a 401, rather than switching to a stored login's token. [...] Generate a fresh token with `claude setup-token` and restart with it, or unset the variable and run `/login`.

- **Tied to one person's subscription** (github-actions page): "an OAuth token is tied to the subscription of the person who ran `claude setup-token`."
- **Organisation restrictions are weaker for it** (Auth): "`claude setup-token` and `/install-github-app`: enforce only `forceLoginMethod`, so they can mint a token in a different organization".
- **Token shape** (CC changelog, 2.1.332): "Changed `CLAUDE_CODE_OAUTH_TOKEN`: its prefix can now end in `oat02-` as well as `oat01-`. Update proxy rules and log scrubbers that match `oat01-`, and mask the whole value".
- `/usage` with such a token shows only part of the limits (CC changelog): "Fixed `/usage` hiding limit bars for setup tokens and `CLAUDE_CODE_OAUTH_TOKEN`: it keeps the session and weekly bars and says why the rest are missing".

How it differs from the interactive login in `~/.claude/.credentials.json`:

| | Interactive login (`/login`, `claude auth login`) | `setup-token` → `CLAUDE_CODE_OAUTH_TOKEN` |
|---|---|---|
| Where it lives | `~/.claude/.credentials.json`, mode 0600 on Linux, or `$CLAUDE_CONFIG_DIR/.credentials.json` (Auth) | Nowhere: printed once, you put it in the environment |
| Contents (observed on this machine, values not read) | `claudeAiOauth` with `accessToken`, `refreshToken`, `expiresAt`, `refreshTokenExpiresAt`, `scopes`, `subscriptionType`; plus MCP OAuth entries | one opaque access token |
| Scopes (observed) | `user:file_upload`, `user:inference`, `user:mcp_servers`, `user:plugins`, `user:privacy_consents:write`, `user:profile`, `user:sessions:claude_code` | `user:inference` |
| Renewal | short-lived access token (hours), refreshed automatically with a rotating refresh token; the process rewrites the file | none |
| End of life | The whole login has an end date that use does not extend (see below) | one year |
| Works with `--bare` | No | No |
| Remote Control, claude.ai connectors | Yes | No |

**The interactive login is time-limited too.** Auth, "Check when a stored login ends":

> To see when the claude.ai login you're using ends, run `claude auth status --text` in your shell. In Claude Code v2.1.318 or later, look for a line that starts with `Sign-in` [...] Before the earlier date, sign in again in the browser with `/login` or `claude auth login`. Using Claude Code doesn't extend the login.

> When the later date is under 10 days away, a `claude -p` run with text output prints `Warning: this sign-in` on stderr, so sign in again before the earlier date.

> Renewing early matters most for sessions that run unattended.

Observed on this machine today: `claude auth status --text` prints `Sign-in ends: between 2026-12-26 and 2026-12-29`, and the credentials file's `refreshTokenExpiresAt` is the same 2026-12-29 instant. The docs do not say how long a login lasts; on this machine it ends about three weeks from today. CC changelog 2.1.318: "Added the date a stored claude.ai sign-in ends to `claude auth status` (`loginExpiresAt`) and to `claude -p` JSON results (`credential_expires_at`)".

---

## 2. Credential precedence, a second instance with its own `CLAUDE_CONFIG_DIR`/`HOME`, refresh-token rotation

**Answer (confidence: high).**

### Precedence (Auth, "Authentication precedence")

> When multiple credentials are present, Claude Code chooses one in this order:
> 1. Cloud provider credentials, when `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX`, or `CLAUDE_CODE_USE_FOUNDRY` is set.
> 2. `ANTHROPIC_AUTH_TOKEN` environment variable. Sent as the `Authorization: Bearer` header.
> 3. `ANTHROPIC_API_KEY` environment variable. Sent as the `X-Api-Key` header. [...] In non-interactive mode (`-p`), the key is always used when present.
> 4. `apiKeyHelper` script output.
> 5. `CLAUDE_CODE_OAUTH_TOKEN` environment variable. A long-lived OAuth token generated by `claude setup-token`. Use this for CI pipelines and scripts where browser login isn't available.
> 6. Anthropic profile and federation credentials [...]
> 7. Subscription OAuth credentials from `/login`. This is the default for Claude Pro, Max, Ultra, Team, and Enterprise users.

Consequences for a headless wrapper:

- A stray `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in the environment silently wins over the subscription in `-p` mode and bills the API ("In non-interactive mode (`-p`), the key is always used when present"). An `apiKeyHelper` in a loaded settings file wins too.
- `apiKeyHelper`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` "apply to the CLI and the surfaces that wrap it, including the VS Code extension, the Agent SDK, and GitHub Actions" (Auth).
- `--bare` reads none of the OAuth sources: "In bare mode, Claude Code never reads OAuth credentials or the system keychain" (Headless).
- `claude auth status` JSON has `authMethod`, "one of `none`, `claude.ai`, `oauth_token`, `api_key`, `api_key_helper`, or `third_party`" (CLI ref), so a wrapper can check which credential a given environment resolves to without sending a prompt.

### A second instance with a different `CLAUDE_CONFIG_DIR`

It needs its own login (or a token in the environment). Auth, "Log in with multiple accounts":

> give each account its own configuration directory. [...] Each directory has its own settings, session history, and claude.ai login or API key.

> After you open a new terminal and run `claude-work` for the first time, Claude Code walks you through login and setup for the new directory.

Auth, "Credential management":

> If you've set the `CLAUDE_CONFIG_DIR` environment variable, Claude Code keeps the `.credentials.json` file under that directory instead

The SDK docs say what happens with a fresh config directory and name three ways out (SDK session storage, "Dual-write architecture"):

> If you set `CLAUDE_CONFIG_DIR` to a temp directory and sign in with a claude.ai login or an `apiKeyHelper` in your user `settings.json`, the run fails with `Not logged in`. To authenticate the run, set a long-lived token, set an API key, or copy your config files:
> * **Long-lived token**: if you run the agent yourself under your own Claude subscription, set `CLAUDE_CODE_OAUTH_TOKEN` in `env` to a token from `claude setup-token`.
> * **API key**: set `ANTHROPIC_API_KEY` in `env`.
> * **Config files**: if you sign in through files in your usual config directory, such as OAuth credentials or an `apiKeyHelper` in your user `settings.json`, copy them into the temp directory.

Nothing found about a different `HOME` specifically. The default credentials path is `~/.claude/.credentials.json`, so a different `HOME` without `CLAUDE_CONFIG_DIR` is a different, empty config directory (inference from the documented path, not a quote).

### Refresh-token rotation and sharing a login between instances

Documented facts:

- Env vars, row `CLAUDE_CODE_OAUTH_REFRESH_TOKEN`: "A refresh token works once, because the exchange replaces it."
- Troubleshoot, "Not logged in or token expired":

  > Parallel sessions on one machine share a saved login and coordinate its renewal so that only one process refreshes the token at a time.

  > Before v2.1.211, waking the machine from sleep could cause two sessions to renew with the same token, which revoked the saved login and prompted every open session to log in again at once.

- Errors, "Login expired":

  > Claude Code tried to renew your saved claude.ai login and the OAuth service rejected the stored refresh token, so Claude Code cleared the saved credentials.

- Errors, "Could not refresh your login because another Claude Code process is refreshing it": the coordination is a "shared refresh lock" held by "Another Claude Code process on the same machine"; the `-p`/SDK error code is `server_error` and it is "usually transient".
- Errors, "Not logged in": "If `claude -p` jobs exit with this message when someone signs in again to the same claude.ai account and organization, update Claude Code where that sign-in runs. Before v2.1.318, Claude Code removed the stored login during that sign-in, before saving the new one."

What follows for per-conversation config directories (reasoning, not a quote):

- The refresh token is single-use and reuse revokes the login. Coordination is documented only for sessions that "share a saved login", i.e. one credentials file. A *copy* of `.credentials.json` in each per-conversation directory gives each copy the same refresh token with no shared lock; the first copy to refresh invalidates the others, and a second refresh with the stale token is the documented "revoked the saved login" case. The "copy your config files" option in the SDK docs is written for a short-lived temp directory, where this does not bite.
- A bind-mounted or symlinked single credentials file is not covered by any documentation found; whether the refresh lock works through it is unverified.
- `CLAUDE_CODE_OAUTH_TOKEN` has no refresh token at all, so it can be handed to any number of instances and config directories without this hazard. That is the documented route for "SDK and automated environments".
- `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` removes credentials (and `CLAUDE_CONFIG_DIR`) from the environment of Bash commands, hooks and stdio MCP servers that Claude Code starts, while "The Claude Code process keeps the credentials for its own API calls" (Env vars). On Linux it "also runs Bash subprocesses in an isolated PID namespace so they can't read host process environments through `/proc`".

---

## 3. Policy: what a Pro/Max subscriber may do with the subscription login

**Answer in one line:** (a) allowed and documented; (b) allowed for the subscriber's own use, prohibited as soon as it becomes a product that offers Claude login or plan limits to other people; (c) not addressed by any official text found. Confidence: (a) high, (b) high for personal use, (c) unverified.

### The governing texts

Legal, "Usage policy" (page shows no date; fetched 2026-12-08):

> Advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK.

Legal, "Authentication and credential use":

> **OAuth authentication** is intended exclusively for purchasers of Claude Free, Pro, Max, Ultra, Team, and Enterprise subscription plans and is designed to support ordinary use of Claude Code and other native Anthropic applications.

> **Developers** building products or services that interact with Claude's capabilities, including those using the Agent SDK, should use API key authentication through Claude Console or a supported cloud provider. Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. Moreover, developers may not collect, store, or intermediate Claude.ai credentials or session tokens — sign-in to a Claude account must complete through Anthropic's own flow.

> Nor does it prevent an end user from signing in to the unmodified Claude Code binary with their own Claude subscription, including where a platform hosts Claude Code as described under *Can customers offer Claude Code in their products?* above.

> Anthropic reserves the right to take measures to enforce these restrictions and may do so without prior notice.

Legal, "Can customers offer Claude Code in their products?":

> **The Claude Code binary must not be modified.** Claude Code must be installed and run as published by Anthropic, and customers may not remove, disable, or restrict any authentication method built into it

> **Customers may not pay for, resell, or intermediate Claude usage on their end users' behalf.** Each end user must authenticate with their own Anthropic API key, Claude subscription plan credentials, or 3P inference provider credential

SDK overview and SDK quickstart (same note on both):

> Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK. Use the API key authentication methods described in the Quickstart instead.

SDK overview, "License and terms":

> Use of the Claude Agent SDK is governed by Anthropic's Commercial Terms of Service, including when you use it to power products and services that you make available to your own customers and end users

Consumer Terms (Effective Oct 8, 2025; these govern Free, Pro, Max, Ultra per the Legal page), section 2:

> You may not share your Account login information, Anthropic API key, or Account credentials with anyone else. You also may not make your Account available to anyone else.

Consumer Terms, section 3 (list of things you may not do):

> Except when you are accessing our Services via an Anthropic API Key or where we otherwise explicitly permit it, to access the Services through automated or non-human means, whether through a bot, script, or otherwise.

Usage Policy (Effective Nov 12, 2026) has one line that touches the other side of the bridge: users may not "Engage in actions or behaviors that circumvent the guardrails or terms of other platforms or services".

### (a) `claude -p` automation on the subscriber's own machine — allowed

This is the "otherwise explicitly permit it" case: the documentation describes it as a supported path.

- Auth: "`CLAUDE_CODE_OAUTH_TOKEN` [...] Use this for CI pipelines and scripts where browser login isn't available."
- Errors: "For automation that can't sign in interactively, authenticate with `ANTHROPIC_API_KEY` or generate a long-lived token with `claude setup-token`."
- Help: SDK with plan (dated October 30, 2026): "when you're signed in with your Claude plan, the Claude Agent SDK and `claude -p` still draw from your subscription limits."

The limit on it is "ordinary, individual usage".

### (b) Agent SDK inside a personal self-hosted tool — allowed for yourself

- SDK session storage: "**Long-lived token**: if you run the agent yourself under your own Claude subscription, set `CLAUDE_CODE_OAUTH_TOKEN` in `env` to a token from `claude setup-token`."
- Help: monthly API credits FAQ: "When you're signed in with your Claude plan instead, claude -p and Agent SDK usage still draw from your plan's usage limits".

The line is other people: a tool that lets anyone else use your login, or that offers "claude.ai login or rate limits" as part of a product, is prohibited by the texts above.

### (c) A self-hosted service where another AI product sends the prompts — not addressed

No official page found says anything about a non-Anthropic AI (here: a chat product acting as MCP client) driving a subscriber's own Claude Code. What the texts do say:

- For it: the binary is unmodified and runs on the subscriber's machine; sign-in went through Anthropic's own flow; no third-party developer holds the credential; `claude -p` and scripts are a documented use; the only account involved is the subscriber's.
- Against it or unclear: the standard is "ordinary, individual usage" and "ordinary use of Claude Code"; Consumer Terms forbid making "your Account available to anyone else" and automated access except where "explicitly" permitted; nothing explicitly permits a third-party AI as the prompt author. Help: SDK with plan mentions "third-party app usage" drawing from subscription limits, which shows third-party apps on a plan exist as a category, but it does not define which are allowed.
- Enforcement can come "without prior notice".

The Legal page gives the route for a real answer: "For questions about permitted authentication methods for your use case, please contact sales."

### What is explicitly prohibited (collected)

1. Third-party developers offering Claude.ai login in their own applications (Legal; SDK overview).
2. Routing requests through Free/Pro/Max/Ultra plan credentials on behalf of the developer's users (Legal).
3. Collecting, storing or intermediating Claude.ai credentials or session tokens (Legal).
4. Paying for, reselling or intermediating Claude usage on end users' behalf (Legal).
5. Modifying the Claude Code binary, or removing/disabling/restricting its authentication methods, when offering it in a product (Legal).
6. Sharing account login or credentials, or making the account available to anyone else (Consumer Terms §2).
7. Automated/non-human access outside an API key or an explicit permission (Consumer Terms §3).
8. Reselling the Services (Consumer Terms §3).
9. Using "Claude Code"/"Claude Code Agent" branding for an SDK-based product (SDK overview, branding guidelines).

### Changes during 2026

| Date | Change | Source type |
|---|---|---|
| Jan 2026 | Anthropic staff state third-party harnesses on subscriptions are prohibited; technical blocking begins | Press-reported (The Register 2026-02-20, citing staff posts) |
| ~19–20 Feb 2026 | Legal page gains explicit "Authentication and credential use" wording. Press quotes the then-text: "Using OAuth tokens obtained through Claude Free, Pro, or Max accounts in any other product, tool, or service" [is not permitted]. That sentence is **not** on the page today; today's wording is the one quoted above, and the page carries no revision date | Press-reported for the date and old text; today's text official |
| 4 Apr 2026 | Subscriptions stop covering third-party tools such as OpenClaw; API key or extra usage required | Press-reported (VentureBeat 2026-05-13) |
| 13 May 2026 | Announcement: from 15 June, Agent SDK, `claude -p`, GitHub Actions and third-party apps move off plan limits onto a separate monthly "Agent SDK credit" at API rates ($20 Pro, $100 Max 5x, $200 Max 20x reported) | Press-reported; the help article 15036540 was created for it |
| 15 Jun 2026 | **Paused.** "We've paused the previously-announced changes to Claude Agent SDK usage. For now, nothing has changed: Claude Agent SDK, claude -p, and third-party app usage still draw from your subscription limits." | Official (Help: SDK with plan) |
| 7 Oct 2026 | Max, Ultra, Team get monthly **API** credits ($100 Max, $200 Ultra) usable only with an API key from a linked Console organisation. "Nothing changes for your plan". FAQ: "Is this the same as the Agent SDK credits announced in June? No. That credit isn't available." | Official (Changelog; Help: monthly API credits) |
| ~early Nov 2026 (CLI 2.1.318; SDK 0.2.178 bundling it was uploaded 2026-11-04) | Stored logins have a visible end date; `loginExpiresAt` in `claude auth status`, `credential_expires_at` in `claude -p` JSON, stderr warning 10 days before | Official (CC changelog; Auth) |
| 12 Nov 2026 | Usage Policy effective date | Official |
| 7 Dec 2026 | Usage credits bought from this date expire after 12 months | Official (Help: usage credits) |
| Unknown date in 2026 | An "Ultra" plan exists alongside Pro and Max in all current texts | Official texts, date not found |

Consumer Terms were not revised in 2026 (page shows "Effective Oct 8, 2025").

---

## 4. Billing and limits as of December 2026

**Answer (confidence: high).** With the subscription login, `claude -p` and Agent SDK usage count against the **normal plan limits**, the same pool as interactive Claude Code and Claude chat. There is no separate allowance in effect. Past the limits, work stops unless the subscriber has turned on usage credits, which are billed at standard API rates. The monthly API credits of Max/Ultra/Team are a different thing and are only spent when authenticating with an API key.

Help: SDK with plan (dated October 30, 2026), the whole article body:

> Update October 7, 2026: Claude Max, Ultra, and Team plans now include monthly API credits. They cover the Claude API, Claude Managed Agents, and the Claude Agent SDK and claude -p when you run them with an API key from your linked Claude Console organization. Nothing changes for your plan: when you're signed in with your Claude plan, the Claude Agent SDK and claude -p still draw from your subscription limits.

> Update June 15, 2026: We've paused the previously-announced changes to Claude Agent SDK usage. For now, nothing has changed: Claude Agent SDK, claude -p, and third-party app usage still draw from your subscription limits.

Help: monthly API credits, FAQ "Does this cover claude -p ?":

> API credits cover claude -p and the Claude Agent SDK when you run them yourself with an API key from your linked Claude Console organization, because that usage is billed as Agent SDK usage. When you're signed in with your Claude plan instead, claude -p and Agent SDK usage still draw from your plan's usage limits and don't use your API credits. Runs started by the Claude Code GitHub Action, an IDE extension or the Claude desktop app count as Claude Code usage, so API credits don't cover them, even with -p.

Same article: "Usage is never charged to your Claude plan." and "Separate from your plan limits. The credits don't change your usage limits in Claude, Claude Code, or Claude Cowork."

Limits (Help: Claude Code with Pro/Max/Ultra, dated October 30, 2026):

> Pro and Max plans have a five-hour session limit and a weekly limit. [...] Max and Ultra plans also have a separate weekly limit for Fable. These limits are shared across Claude and Claude Code, meaning all activity in both tools counts against the same limits.

> Important: If you have an ANTHROPIC_API_KEY environment variable set on your system, Claude Code will use this API key for authentication instead of your Claude subscription [...], resulting in API usage charges rather than using your subscription's included usage.

Past the limit (Help: usage credits):

> Instead of being blocked when you reach one of your plan's limits, you can switch to consumption-based pricing at standard API rates and continue your work without interruption.

> Usage credits apply to both Claude conversations and Claude Code terminal usage.

So money is only spent beyond the subscription if usage credits are enabled (opt-in, with an optional monthly spend limit) or if an API key is in the environment.

A small technical difference past the plan allowance (SDK cost tracking): "On a Claude subscription within your plan's included usage, you get the 1-hour TTL on your own turns [...] and Claude Code drops those turns to the 5-minute TTL once you're drawing on usage credits".

Rate-limit signals available to a wrapper: the stream carries a rate-limit event with `status` one of `allowed`, `allowed_warning`, `rejected` and type one of `five_hour`, `seven_day`, `seven_day_opus`, `seven_day_sonnet`, `overage` (SDK Python ref, `RateLimitInfo`); `system/api_retry` events carry `error` categories including `rate_limit`, `billing_error`, `authentication_failed` (Headless).

### What `total_cost_usd` means for a subscription user

It is a locally computed estimate at API list prices. It is not a charge.

SDK cost tracking:

> The `total_cost_usd` and `costUSD` fields are client-side estimates, not authoritative billing data. The SDK computes them locally from a price table bundled at build time, unless a `modelPricing` table is in effect.

> Use these fields for development insight and approximate budgeting. [...] Don't bill end users or trigger financial decisions from these fields.

Costs, note on `/usage`:

> Claude Pro, Max, and Ultra subscribers have usage included in their subscription, so the session cost figure isn't relevant for billing purposes.

Details that matter when parsing it:

- On a resumed session it is cumulative: "When you continue an earlier conversation with `--continue` or `--resume`, the run reports the conversation's whole total, earlier runs' spend included" (Headless). "Before v2.1.277, a session that you resumed through the SDK or `claude -p` started its totals at zero" (SDK cost tracking). Per-turn cost is therefore the difference between consecutive results of the same session.
- It includes subagents; `usage` does not (SDK cost tracking table).
- After a crash the final `error_during_execution` result "may carry zeroed `usage`, `total_cost_usd`, and `modelUsage`".
- `--max-budget-usd` / `max_budget_usd` compares against this same estimate and "counts only the call's own spend: totals restored from a resumed session don't count against it". It works as a runaway guard on a subscription even though no dollars are charged.

---

## 5. Claude Agent SDK for Python as of December 2026

**Answer (confidence: high; fields and methods are observed on the installed 0.2.190).**

- **Package:** `claude-agent-sdk` on PyPI, import `claude_agent_sdk`. **Version 0.2.190**, uploaded 2026-12-04; 162 releases since 0.0.23 (2025-09-28); release cadence is several per week. Requires Python >= 3.10, MIT. Dependencies: `anyio`, `jsonschema`, `mcp>=1.23,<3`, `sniffio`. The TypeScript package `@anthropic-ai/claude-agent-sdk` is at 0.3.337; the CLI on npm is at 2.1.337.
- **It executes by spawning the Claude Code CLI as a subprocess and talking stream-JSON over stdio.** SDK hosting: "When your code calls `query()`, the SDK spawns a separate `claude` CLI process and talks to it over stdio. That subprocess owns the shell, the working directory, and the JSONL session transcripts on local disk." Observed: the command line always starts `<cli> --output-format stream-json --verbose ... --input-format stream-json`.
- **The CLI is bundled.** SDK quickstart: "Both the TypeScript and Python SDKs bundle a native Claude Code binary, so most installs need no separate Claude Code install." SDK hosting: "The bundled binary is pinned to the SDK package version, so updating the SDK is how you update the CLI." Observed: the Linux x86_64 wheel is 187 MB and contains `claude_agent_sdk/_bundled/claude` (428 MB unpacked), version **2.1.337**, newer than the 2.1.332 installed on the machine. Lookup order (observed): `cli_path` option, else the bundled binary, else `claude` on `PATH`, else a few fixed locations.
- The official repo's `CHANGELOG.md` on `main` stops at 0.2.178, so PyPI is the reliable version source.

### `query()` versus `ClaudeSDKClient` (SDK Python ref)

| Feature | `query()` | `ClaudeSDKClient` |
|---|---|---|
| Session | Creates a new session by default | Reuses same session |
| Conversation | Single exchange | Multiple exchanges in same context |
| Connection | Managed automatically | Manual control |
| Streaming input | Supported | Supported |
| Interrupts | Not supported | Supported |
| Hooks, custom tools | Supported | Supported |
| Continue chat | Manual via `continue_conversation` or `resume` | Automatic |

Signatures (observed): `query(*, prompt: str | AsyncIterable[dict], options=None, transport=None) -> AsyncIterator[Message]`; `ClaudeSDKClient(options=None, transport=None)` with `connect`, `query(prompt, session_id="default")`, `receive_messages`, `receive_response`, `interrupt`, `set_permission_mode`, `set_model`, `stop_task`, `rewind_files`, `get_mcp_status`, `get_context_usage`, `get_server_info`, `reconnect_mcp_server`, `toggle_mcp_server`, `disconnect`, and async context-manager support. A single-shot `query()` "raises after yielding an error result".

### Main `ClaudeAgentOptions` fields (observed on 0.2.190; descriptions from the Python ref)

| Topic | Field(s) | Notes |
|---|---|---|
| Tools available | `tools` | List or preset; an empty list disables all built-in tools (`--tools`) |
| Pre-approved / denied | `allowed_tools`, `disallowed_tools` | `allowed_tools` pre-approves, it does not restrict; deny rules win "even in `bypassPermissions` mode and when a hook returned `allow`" |
| Permission mode | `permission_mode` | `default`, `acceptEdits`, `plan`, `bypassPermissions`, `dontAsk`, `auto` |
| Callback | `can_use_tool` | "invoked only when the permission flow falls through to a prompt. Not invoked for calls auto-approved by `allowed_tools`, allow rules, or `permission_mode`"; returns `PermissionResultAllow` / `PermissionResultDeny` (deny can carry `interrupt=True`) |
| Prompt tool | `permission_prompt_tool_name` | `--permission-prompt-tool` |
| Hooks | `hooks` | In-process Python callbacks for `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`, `Stop`, `SubagentStop`, `PreCompact`, `Notification`, `SubagentStart`, `PermissionRequest`; `include_hook_events` |
| Sessions | `resume`, `continue_conversation`, `fork_session`, `session_id`, `resume_session_at`, `resume_drops_turn` | `session_id` "Must be a valid UUID. Can't be combined with `continue_conversation` or `resume` unless `fork_session` is also set" |
| Limits | `max_turns`, `max_budget_usd`, `task_budget` | "A session doesn't time out on its own" (SDK hosting) |
| Process | `cwd`, `env`, `user`, `cli_path`, `extra_args`, `stderr`, `max_buffer_size` | `env`: "Environment variables merged on top of the inherited process environment"; `cli_path`: "Custom path to the Claude Code CLI executable"; `extra_args`: "Additional CLI arguments to pass directly to the CLI" |
| Settings | `setting_sources`, `settings`, `add_dirs`, `skills`, `plugins`, `agents` | `setting_sources=[]` disables user, project and local settings; default is all three |
| Sandbox | `sandbox` (`SandboxSettings`) | Configures Claude Code's own Bash sandbox: `enabled`, `autoAllowBashIfSandboxed`, `excludedCommands`, `allowUnsandboxedCommands` (default `True`), `network`, `ignoreViolations`, `enableWeakerNestedSandbox`; `failIfUnavailable` and `filesystem` are forwarded too |
| MCP | `mcp_servers`, `strict_mcp_config` | Includes in-process SDK MCP servers (`create_sdk_mcp_server`, `@tool`) |
| Model | `model`, `fallback_model`, `effort`, `thinking`, `system_prompt`, `output_format` | |
| Storage | `session_store`, `session_store_flush`, `enable_file_checkpointing` | |
| Streaming | `include_partial_messages`, `forward_subagent_text` | |

Sandbox caveat for Python (SDK Python ref): "By default, when `enabled` is `True` but the sandbox can't start, commands run unsandboxed with a warning on stderr. [...] Set `"failIfUnavailable": True` in your sandbox settings to stop instead."

### Session APIs

Module-level, synchronous, reading the transcript files directly (observed exports): `list_sessions`, `get_session_info`, `get_session_messages`, `rename_session`, `tag_session`, `fork_session`, `delete_session`, `list_subagents`, `get_subagent_messages`, `project_key_for_directory`, plus `*_from_store` / `*_via_store` variants and `import_session_to_store`, `InMemorySessionStore`, and a `SessionStore` protocol.

Where sessions live and how resume finds them (SDK sessions):

> Claude Code stores sessions under `~/.claude/projects/<encoded-cwd>/*.jsonl`. If you set the `CLAUDE_CONFIG_DIR` environment variable, look under `$CLAUDE_CONFIG_DIR/projects/` instead.

> You can resume from any working directory [...] **Same machine only**: the session file still needs to exist on the current machine. Before v2.1.223, the lookup was scoped to the current project directory and its git worktrees

The session id is on every result: "Read it from the `session_id` field on the result message [...] which is present on every result regardless of success or error."

### Interrupt and cancel

- `ClaudeSDKClient.interrupt()`: "Send interrupt signal (only works in streaming mode)". "When you call `interrupt()` during a response, that response ends with an `error_during_execution` result." The session stays open. "`interrupt()` sends a stop signal but does not clear the message buffer. [...] You must drain them with `receive_response()` before reading the response to a new query."
- `ResultMessage.terminal_reason` of `aborted_streaming` or `aborted_tools` marks an aborted turn.
- `query()` has no interrupt.
- `disconnect()` / leaving the context manager closes the transport (observed in `subprocess_cli.py`): close stdin, wait up to 5 s, then `terminate()`, wait 5 s, then `kill()`. It signals **only the direct child PID**; the child is started with `anyio.open_process` without a new session or process group. An `atexit` handler sends SIGTERM to children that are still tracked. The code's own comment warns that a raw asyncio cancellation (`asyncio.wait_for`, `task.cancel()`) can skip the terminate/kill escalation.

---

## 6. Official guidance for hosting and securing Agent SDK / headless deployments

**Answer (confidence: high).**

Isolation technologies compared (SDK secure deployment):

| Technology | Isolation strength | Performance overhead | Complexity |
|---|---|---|---|
| Sandbox runtime | Good (secure defaults) | Very low | Low |
| Containers (Docker) | Setup dependent | Low | Medium |
| gVisor | Excellent (with correct setup) | Medium/High | Medium |
| VMs (Firecracker, QEMU) | Excellent (with correct setup) | High | Medium/High |

> In all of these configurations, Claude Code (or your Agent SDK application) runs inside the isolation boundary (the sandbox, container, or VM).

bubblewrap is the mechanism Anthropic's own tools use on Linux: sandbox-runtime "Uses OS primitives (`bubblewrap` on Linux, `sandbox-exec` on macOS) to block writes outside allowed paths and reads of denied paths", and it "wraps an entire process in the same Seatbelt or bubblewrap isolation that the built-in Bash sandbox uses. Running Claude Code through the runtime constrains the session's tools, hooks, and MCP servers as well as shell commands" (Sandbox docs). Stated weakness: "Same-host kernel: Unlike VMs, sandboxed processes share the host kernel."

The built-in Bash sandbox alone is not enough for unattended runs (Sandbox docs):

> The sandboxed Bash tool on its own constrains only shell commands, so it is not sufficient for fully unattended runs in either mode. You can layer approaches

> Always run `--dangerously-skip-permissions` sessions inside a container, a VM, or the sandbox runtime, so that file tools, MCP servers, and hooks are also inside the boundary.

Nesting Claude Code's Bash sandbox inside an outer sandbox: "Unprivileged containers need `enableWeakerNestedSandbox`"; inside one, bubblewrap "can't mount a fresh `/proc` filesystem, so sandboxed commands fail with a `bwrap` error such as `Can't mount proc on /newroot/proc: Operation not permitted`. [...] Only use this setting when the outer container already provides the isolation boundary you need". On Ubuntu, AppArmor's restriction on unprivileged user namespaces can stop bubblewrap; the docs give the AppArmor profile and the `sysctl` to check.

Credentials — the proxy pattern (SDK secure deployment):

> The recommended approach is to run a proxy outside the agent's security boundary that injects credentials into outgoing requests. The agent sends requests without credentials, the proxy adds them, and forwards the request to its destination.

> `export ANTHROPIC_BASE_URL="http://localhost:8080"` — This tells Claude Code and the Agent SDK to send sampling requests to your proxy instead of the Claude API directly. Your proxy receives plaintext HTTP requests, can inspect and modify them (including injecting credentials), then forwards to the real API.

SDK hosting, "Auth and secrets": "the subprocess reads `ANTHROPIC_API_KEY` from its environment. Supply it from your secret manager, or set `ANTHROPIC_BASE_URL` to route model calls through a proxy that injects the key outside the container." "**Inbound**: put authentication at a gateway in front of the agent container." "**Outbound tools**: keep tool credentials out of the agent environment."

The proxy guidance is written for API keys. No page describes injecting a **subscription OAuth token** through a proxy, and the Legal page forbids developers to "intermediate Claude.ai credentials or session tokens" (written about third-party developers). Env vars also notes that with `ANTHROPIC_BASE_URL` pointing at another host, "Remote Control is disabled".

Network (SDK hosting): "The SDK needs outbound HTTPS to `api.anthropic.com`". "For production, route outbound traffic through an egress proxy that enforces domain allowlists, injects credentials, and logs requests." Warning: "Within your proxy's allowlist, the agent can send data to any allowed domain." Node's `fetch()` ignores `HTTP_PROXY` by default; "in Node 24+ you can set `NODE_USE_ENV_PROXY=1`".

Filesystem (SDK secure deployment): mount only what is needed, read-only where possible; "**Avoid mounting sensitive host directories like `~/.ssh`, `~/.aws`, or `~/.config`**"; exclude `.env`, `~/.git-credentials`, `.npmrc`, `*.pem` and similar even from read-only mounts.

Isolation between sessions in one host (SDK hosting, "Multi-tenant isolation"):

> * Pass [...] `setting_sources=[]` in Python to skip user, project, and local settings.
> * Set `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in `env`.
> * Point `CLAUDE_CONFIG_DIR` at a per-tenant directory so tenants do not share the `~/.claude.json` global config.
> * Use a per-tenant working directory. Pass `cwd` explicitly on every `query()` call.

"What settingSources does not control" (SDK features): managed policy, `~/.claude.json`, auto memory, and claude.ai MCP connectors ("Loaded when the session authenticates with your claude.ai login. Not loaded when `CLAUDE_CODE_OAUTH_TOKEN` holds a token from `claude setup-token`").

Headless-specific warning (Headless):

> If you omit `--bare`, `claude -p` runs the hooks in a project's `.claude/settings.json` and connects the MCP servers in its `.mcp.json`, even in a folder you've never trusted. You see no workspace trust dialog and no per-server approval prompt.

Resources and lifecycle (SDK hosting): "1 GiB RAM, 5 GiB disk, and 1 CPU per agent is a reasonable starting point"; "No top-level session timeout [...] Set `max_turns`"; "Memory growth over long sessions: Cap session length or recycle subprocesses periodically."

Unattended permissions (Headless): `--permission-prompts none` or `permissions.denyInsteadOfPrompting` so that "Anything that would prompt is denied" instead of the run waiting; `dontAsk` mode "denies every call that would otherwise prompt". Since v2.1.302 a `claude -p` run starts in Manual mode when nothing sets a mode.

---

## 7. Comparison for the bridge: SDK versus spawning `claude -p --output-format stream-json`

**Answer (confidence: high for the facts; the ranking at the end is this note's judgement).** Both routes run the same CLI over the same stream-JSON protocol, so sandboxing, auth, sessions and billing behave identically. The SDK adds a typed message parser, in-process callbacks and session helper functions; it takes away control over how the process is spawned.

| Need | Direct `claude -p` | Python Agent SDK 0.2.190 |
|---|---|---|
| Wrap the agent in our own bubblewrap | We build the argv, so `bwrap ... claude -p ...` is direct | Possible only indirectly: `cli_path` pointing at a wrapper script that execs `bwrap ... claude "$@"`, or a custom `Transport`. The `Transport` class is documented in its own docstring as "internal API [...] may change or remove this abstract class in any future release". The bundled 428 MB binary sits in `site-packages` and must be visible inside the sandbox, or `cli_path` must point at the system CLI (then SDK and CLI versions can drift; the SDK only logs a warning for an old CLI) |
| Scrubbed environment | We pass exactly the env we choose | Not possible through options: observed `process_env = {**os.environ minus CLAUDECODE, "CLAUDE_CODE_ENTRYPOINT": "sdk-py", **options.env, "CLAUDE_AGENT_SDK_VERSION": ...}`. `env` only adds or overrides. The server's own environment is inherited unless the server process itself is clean or the `cli_path` wrapper does `env -i`/`bwrap --clearenv` |
| Kill the whole tree on cancel | We choose `start_new_session`/process group/cgroup and `bwrap --die-with-parent --unshare-pid`, then signal the group. The CLI itself helps: "On SIGTERM, Claude Code terminates the process tree of any Bash command that is still running" and exits 143; "To end the turn instead, send SIGINT [...] before you stop the process" | `disconnect()` closes stdin, waits 5 s, SIGTERM, waits 5 s, SIGKILL, all on the direct child only; no process group. With a `bwrap` wrapper as the child, tree cleanup depends on bwrap flags we would have to set in the wrapper anyway. A raw asyncio cancel can skip the escalation (code comment). Graceful mid-turn stop is easier: `client.interrupt()` |
| Parse the final result | One JSON object per line; find `type == "result"` ("Find each `result` message by `type`, because a message such as a task notification can follow a result and start another turn"). Fields: `subtype`, `is_error`, `result`, `session_id`, `total_cost_usd`, `usage`, `modelUsage`, `permission_denials`, `num_turns`, plus `credential_expires_at`. The schema is documented in the TypeScript reference; we own a small parser and must tolerate new message types | Typed `ResultMessage` dataclass with the same fields (`total_cost_usd` and `usage` are optional), `AssistantMessage` blocks, `RateLimitEvent`; unknown types handled by the library. `query()` raises after yielding an error result |
| Resume across process restarts | `--resume <id>` (or `--session-id <uuid>` to choose the id up front); state is the JSONL under `$CLAUDE_CONFIG_DIR/projects/`. Works from any cwd since 2.1.223, same machine | Same mechanism: `resume=<id>`, `session_id=`. Adds `list_sessions`, `get_session_messages`, `fork_session`, `delete_session`, and `SessionStore` mirroring for other hosts. `ClaudeSDKClient` keeps one subprocess alive between turns, which a restart loses; after a restart it is `resume` either way |
| Permission decisions in our code | Static only: `--allowedTools`, `--disallowedTools`, `--permission-mode`, `--permission-prompts none`, settings, or an MCP tool via `--permission-prompt-tool`, or command hooks in settings (which `--bare` skips) | `can_use_tool` and hook callbacks run in our Python process, per call |
| Version control of the CLI | The CLI we installed and tested; auto-update must be managed | Pinned to the SDK release; every SDK bump is a CLI bump (several a week) |
| Dependencies | none | `anyio`, `mcp`, `jsonschema`; 187 MB wheel |
| Future default change | "`--bare` is the recommended mode for scripted and SDK calls that don't need hooks, and will become the default for `-p` in a future release", and bare mode never reads OAuth. A subscription-authenticated `-p` call may need an explicit opt-out one day | Same underlying risk; the SDK would presumably track it, unverified |
| Interrupted turn on resume | "When you resume the session, Claude Code leaves the interrupted turn as it is, and your next prompt drives the conversation"; `CLAUDE_CODE_RESUME_INTERRUPTED_TURN=1` changes that | same |

Judgement for the four hard requirements (own bubblewrap, scrubbed env, tree kill, restart-safe resume): the direct CLI gives all four with ordinary `asyncio.create_subprocess_exec` code and no private API. The SDK makes the first three harder and the fourth no easier. What the SDK would buy is `can_use_tool`/hook callbacks, `interrupt()`, typed messages and the session listing functions; the listing functions are plain file readers and can be used from the SDK without using its transport at all.

---

## Open questions / could not verify

1. **Case (c) policy.** No official text covers a non-Anthropic AI product sending the prompts to a subscriber's own Claude Code. Only Anthropic can settle it (the Legal page points to sales contact).
2. **How long an interactive login lasts.** The docs give no number. This machine shows an end date about three weeks out; the start date is unknown, so the total is not derivable from here.
3. **Scope of the `setup-token` token.** `user:inference` only is read from the minified binary, not from documentation.
4. **Whether the refresh lock works across different `CLAUDE_CONFIG_DIR`s that share one credentials file** (bind mount or symlink). Not documented. Copies of the file are expected to break on first refresh (reasoning from "A refresh token works once").
5. **Whether `claude -p` with `CLAUDE_CODE_OAUTH_TOKEN` inside a network-restricted sandbox needs any host besides `api.anthropic.com`.** SDK hosting names only that host; not tested here because no prompt was sent.
6. **The February 2026 Legal-page wording and the April 2026 third-party cutoff** rest on press reports; the current Legal page has different wording and no revision date. When the wording changed again is unknown.
7. **Whether the paused "Agent SDK credit" will return.** The June 15 notice says "For now".
8. **When `--bare` becomes the default for `-p`**, and what the opt-out will be.
9. **`credential_expires_at` in `-p` JSON results**: in the changelog for 2.1.318, not seen in a real result today (no prompt was sent).
10. **Usage-credit state of this account** (on or off, spend limit) was not checked; it decides whether hitting a limit costs money or stops work.

---

## Implications for the bridge design

1. **Authenticate the sandboxed runs with `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, not with copies of `.credentials.json`.** It is the documented route for automation, has no refresh token to race over, works with any number of per-conversation `CLAUDE_CONFIG_DIR`s, and loads no claude.ai connectors into the sandbox. Store it once outside the sandbox (file mode 0600), inject it only into the agent process's environment, mask the whole value in logs (`sk-ant-oat01-`/`oat02-` prefixes), and plan a yearly rotation with an expiry check.
2. **Do not pass `--bare`.** Bare mode ignores OAuth entirely. Get isolation from flags instead: `--setting-sources ""` (or a controlled list), `--strict-mcp-config`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, a per-conversation `CLAUDE_CONFIG_DIR`, explicit `cwd`. Pin the CLI version and re-test on upgrade, because `-p` is announced to default to bare in a future release.
3. **Scrub the environment by construction.** Start from an empty env and add only what is needed. `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, an `apiKeyHelper` in a loaded settings file, or `CLAUDE_CODE_USE_*` all outrank the subscription and would move usage to API billing. Verify per environment with `claude auth status --json` (`authMethod` should read `oauth_token`). Set `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` so Bash commands inside the session do not inherit the token.
4. **Spawn `claude -p --output-format stream-json --verbose` directly; do not put the SDK's transport in the path.** We own the bwrap argv, the environment, the process group and the kill sequence. On cancel: SIGINT first (ends the turn and records a result), then SIGTERM to the group (exit 143, Bash children killed), then SIGKILL; `bwrap --die-with-parent --unshare-pid` as the backstop. The SDK can still be imported for `list_sessions`/`get_session_messages` if wanted.
5. **Sessions:** generate the UUID ourselves and pass `--session-id` on the first turn, `--resume <id>` afterwards; keep `$CLAUDE_CONFIG_DIR/projects/` on persistent disk outside the sandbox's tmpfs. Resume survives a bridge restart because the state is the JSONL file. After a killed turn the next prompt simply continues the conversation; decide deliberately about `CLAUDE_CODE_RESUME_INTERRUPTED_TURN`.
6. **Result parsing:** read every line, keep the last `type == "result"`, treat `is_error`/`subtype` as the outcome, tolerate unknown message types. Report `total_cost_usd` to the caller only as "estimated API-price equivalent", and as a per-turn delta (it is cumulative on resumed sessions). Surface rate-limit events and `authentication_failed` distinctly so ChatGPT gets "plan limit reached, resets at …" rather than a generic failure.
7. **Usage is the subscriber's ordinary plan pool.** Every delegated task competes with interactive Claude Code and chat for the five-hour and weekly limits. Add `--max-turns` and `--max-budget-usd` (as a runaway guard), a concurrency cap, and decide whether usage credits stay off so that a runaway caller stops at the limit instead of spending at API rates.
8. **Unattended permissions:** use `--permission-mode` plus explicit `--allowedTools`/`--disallowedTools` and `--permission-prompts none`, so nothing waits for an answer. Because the whole process sits in our bubblewrap, Claude Code's own Bash sandbox is optional; if enabled inside bwrap it needs `enableWeakerNestedSandbox` and, in Python SDK terms, `failIfUnavailable`.
9. **Policy posture:** the design is on documented ground for "own machine, own subscription, unmodified binary, scripts" and on undocumented ground for "prompts authored by another vendor's AI". Keep it strictly single-user (the bridge must authenticate the one ChatGPT account and nobody else), never expose the token or a login flow through the bridge, and keep an `ANTHROPIC_API_KEY` mode as a configuration switch: Max includes $100/month of API credits that cover exactly "claude -p and the Claude Agent SDK when you run them yourself with an API key", which is unambiguous under the Commercial Terms.
10. **Monitor login health without spending tokens:** poll `claude auth status --json` for `loginExpiresAt` (interactive login) and track the setup-token's mint date ourselves; alert well before either ends.
