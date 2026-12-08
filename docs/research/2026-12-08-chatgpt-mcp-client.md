# ChatGPT (web) as an MCP client: custom MCP servers, plugins, Secure MCP Tunnel

Verified on 2026-12-08

Method: every quote below was read today from the page named next to it (raw Markdown twins of
`developers.openai.com` / `learn.chatgpt.com` pages fetched with `curl <url>.md`, help-center pages fetched
as HTML). Help-center pages show relative dates ("Updated: 5 days ago"); they are recorded as shown.
Community posts are labelled **community-reported** and are never the only support for a "high" claim.

Naming has changed since 2025 and old hints are stale:

- `platform.openai.com/docs/guides/developer-mode` now 301-redirects to
  `https://developers.openai.com/api/docs/guides/developer-mode`, whose content is byte-identical to
  `https://developers.openai.com/api/docs/guides/custom-mcp-server` and is titled **"Add custom MCP server"**.
- The help article 12584461 is now titled **"Connecting custom MCP servers in ChatGPT"** (was "Developer mode,
  and full MCP connectors in ChatGPT").
- "Apps SDK" docs moved to `developers.openai.com/plugins/...` ("ChatGPT plugins and Apps SDK"). A custom
  MCP server is now added "as a plugin". "Connectors" → "apps" → now packaged in "plugins".
- ChatGPT web has two tabs, **Chat** and **Work**; the quickstart tests a custom MCP plugin in **Work**.
- New first-party feature: **Secure MCP Tunnel** (outbound-only tunnel run by OpenAI, client `tunnel-client`).

---

## 1. How a ChatGPT web user adds a custom remote MCP server

**Answer.** Go to `https://chatgpt.com/plugins` → plus button → **Add custom MCP server** → name (+ optional
description) → under **Connection** enter the **Server URL** *or* choose **Tunnel** (Secure MCP Tunnel) →
choose authentication → tick **I understand and want to continue** → **Create as a plugin**. Then open the
plugin in the personal plugins view, **install** it, start a new conversation, type `@` and select the plugin.
Turning on "Developer Mode" first is no longer required in the current Plugins experience; the risk
acknowledgement is per server. Web only (not mobile). Workspace permission ("Create plugins with MCPs") applies
in managed workspaces.

Quotes:

- `https://developers.openai.com/api/docs/guides/custom-mcp-server` (no date on page):
  > "**Add an MCP server as a plugin:** 1. Go to [ChatGPT Plugins](https://chatgpt.com/plugins). 2. Select the
  > plus button, then **Add custom MCP server**. 3. Enter a name and, optionally, a description. Under
  > **Connection**, enter your **Server URL**, or select **Tunnel** for a Secure MCP Tunnel. 4. Configure
  > authentication for your server. 5. Review the risk warning and select **I understand and want to
  > continue**. 6. Select **Create as a plugin**."
  >
  > "Find the resulting plugin in your personal plugins or the workspace where you created it. Install it
  > before using it in a conversation."
  >
  > "**Access:** Use ChatGPT on the web. Workspace permissions and security restrictions, including Lockdown,
  > apply to adding and using custom MCP servers."
  >
  > "**Use apps in conversations:** In the prompt box, type `@` and select your installed plugin."
- `https://help.openai.com/en/articles/12584461` ("Connecting custom MCP servers in ChatGPT", "Updated: 5 days ago"):
  > "In the current Plugins experience, add a custom MCP server directly from Plugins. You don’t need to turn
  > on Developer Mode first. Instead, review and acknowledge the risk warning for each server you add."
  >
  > "Can I connect custom MCP servers on mobile? No - web only."
- `https://developers.openai.com/plugins/quickstart`:
  > "This tutorial creates a personal plugin by connecting an MCP server. By the end, you will find the plugin
  > in your personal Plugins directory and invoke its tool from ChatGPT Work on the web."
  >
  > "4. At the top of the homepage, switch the tab from **Chat** to **Work**. 5. Start a new Work chat. In the
  > prompt box, type `@` and select your plugin to invoke it directly."
- Legacy path still described in the help article (for accounts that show "Apps" instead of "Plugins"):
  > "Authorized users (including admins/owners): from user settings, go to Apps > Create. … Select Scan Tools …
  > Select Create. … In legacy user settings, a draft app appears under Settings > Apps > Enabled Apps. The
  > draft app has the label Dev next to its name."
- Workspace-admin path (`custom-mcp-server` page): "In the Admin console, go to **Plugins** → **Add** →
  **Create MCP plugin**."

Important usage detail (help article 12584461):
> "App selection applies to the message where you use it, not the entire conversation. You do not need to
> reselect an app to discuss or reference results already in the chat. @mention the app again when a follow-up
> needs new data or another app action."

---

## 2. Which plans get full tools (read AND write)

**Answer: the official sources disagree; treat write tools on Plus/Pro as NOT guaranteed until tested on the
real account.**

| Source (all fetched 2026-12-08) | What it says |
|---|---|
| Help center 12584461 ("Updated: 5 days ago") | Full MCP (write) = Business, Enterprise, Edu only. Pro = read/fetch only. Plus/Free/Go not mentioned. |
| `chatgpt.com/pricing` comparison table | "Developer mode (beta)": Free No, Go No, **Plus Yes, Pro Yes**. "Create & share Plugins": Free No, Go/Plus/Pro Yes. |
| Dev docs `custom-mcp-server` | "ChatGPT supports both read and write tools from your server." No plan list (an older version listed Pro, Plus, Business, Enterprise, Education — seen only in a search-engine snippet today, not on the live page). |
| Dev docs quickstart | Describes creating a **personal** plugin from an MCP server (example tool is read-only). |

Quotes:

- Help center 12584461:
  > "Custom MCP server connections and full MCP support are available for ChatGPT Business and Enterprise/Edu
  > customers on ChatGPT web."
  >
  > "Are apps and full MCP beta available to Pro users? Pro users can build apps using the Apps SDK. Full MCP
  > is only available to Business and Enterprise/Edu users, currently. Pro users can connect custom MCP servers
  > with read/fetch permissions."
  >
  > "Business plans: Only admins and owners can create and publish plugins for custom MCP servers for a
  > Business workspace."
  >
  > "Enterprise/Edu plans: Admins and owners can create and test connections to custom MCP servers. Admins can
  > use role-based access control (RBAC) to grant selected members permission to create connections to custom
  > MCP servers … Only admins and owners can publish apps for the workspace."
- Pricing page HTML (screen-reader strings): "Plan: Free, Feature: Developer mode (beta), No" …
  "Plan: Plus, Feature: Developer mode (beta), Yes" … "Plan: Pro, Feature: Developer mode (beta), Yes".
- Help center 20001256 ("Plugins in ChatGPT", "Updated: 3 days ago"):
  > "Create plugins with MCPs: Allows members to create plugins that use MCP servers. Off by default for
  > Enterprise."
- `https://learn.chatgpt.com/docs/enterprise/apps-and-connectors`: permission table row
  "Create plugins with MCPs | Use developer mode to create custom app connections."
- Help center 20001497 ("Troubleshooting plugins and apps", "Updated: 3 days ago"): "On Free and Go accounts,
  you can discover plugins through the directory and recommendations, but plugin extensions are not available
  to these plans."
- Deep research: "Deep research can use custom apps, but for read/fetch actions only - not for write actions."
  (12584461)

Community-reported (not verified): a Plus user reports running a custom MCP gateway from ordinary Chat
(community.openai.com thread 1397358, Sept 2026); third-party guides (Nov 2026) call "Write tools on Plus and
Pro" "unclear; OpenAI's pages conflict".

Summary by plan (best reading):

- **Free / Go:** no custom MCP server ("Developer mode (beta): No"). Confidence: medium.
- **Plus:** can add a custom MCP server per pricing page; write tools undocumented. Confidence: low/unverified.
- **Pro:** can add; help center says read/fetch only. Confidence: medium (official but contradicted by the
  dev-docs wording).
- **Business:** full MCP incl. write; only admins/owners create/publish. Confidence: high.
- **Enterprise / Edu:** full MCP incl. write; admins/owners, or members granted "Create plugins with MCPs"
  via RBAC (off by default for Enterprise). Confidence: high.

---

## 3. Transport requirements

**Answer.** ChatGPT accepts **Streamable HTTP and SSE** servers; docs recommend Streamable HTTP "typically at
`/mcp`" (the path is a convention; the URL you enter must include the path). A directly connected server must
be a **public HTTPS** endpoint. `localhost` / private addresses are **not** reachable directly; the documented
options are (a) any HTTPS forwarding tunnel for testing, or (b) OpenAI's **Secure MCP Tunnel**, where
`tunnel-client` runs next to the server, makes outbound-only HTTPS long-polls to `api.openai.com:443`, and
forwards to an HTTP URL (may be `localhost`) or a stdio command.

Quotes:

- `custom-mcp-server`: "Supported MCP protocols: SSE and streaming HTTP."
- `https://developers.openai.com/plugins/deploy/connect-chatgpt`:
  > "The MCP server is reachable through a public HTTPS endpoint or Secure MCP Tunnel. A public endpoint
  > supports streamable HTTP, typically at `/mcp`, or the tunnel can reach its configured stdio or HTTP MCP
  > server."
  >
  > "For a public endpoint, enter the MCP server URL, including the `/mcp` path."
  >
  > "Use Secure MCP Tunnel to connect a private MCP server in ChatGPT without exposing the server to the
  > public internet. A development tunnel or another HTTPS forwarding service can also provide an endpoint for
  > local testing."
- Help center 12584461: "Can I connect to a local MCP server? Not directly. ChatGPT connects to remote MCP
  servers. If your MCP server runs on a private network, on-premises, or on a developer machine, use Secure
  MCP Tunnel to connect it to supported OpenAI products without exposing the server to the public internet."
- `https://developers.openai.com/api/docs/guides/secure-mcp-tunnels`:
  > "Run `tunnel-client` inside the network that can already reach your MCP server; it opens an outbound HTTPS
  > path to OpenAI, pulls queued MCP work, forwards requests locally, and returns responses through the same
  > tunnel."
  >
  > "`tunnel-client` does not need inbound internet access." Network row: "Host running `tunnel-client` →
  > `api.openai.com:443` over HTTPS on `/v1/tunnel/*` — Default polling and response posting."
  >
  > "You need: A `tunnel_id` from Platform tunnel settings. A runtime API key for `tunnel-client`. An MCP
  > server that `tunnel-client` can reach over stdio or HTTP from inside your network."
  >
  > "For an HTTP MCP server, use `--mcp-server-url https://mcp.internal.example.com/mcp` instead of
  > `--mcp-command`."
  >
  > "For personal accounts, use the personal Platform organization that belongs to that account. For ChatGPT
  > and Codex testing, associate the tunnel with the target ChatGPT workspace and the Platform organization
  > that Codex will use."
  >
  > "Secure MCP Tunnel supports private MCP connections, including custom MCP server testing. It does not
  > support public plugin submission or distribution."
- `tunnel-client` repo (`github.com/openai/tunnel-client`, latest release **v0.0.22**, published 2026-12-02;
  linux-amd64 and linux-arm64 zips exist), `docs/architecture.md`:
  > "**Streaming semantics**: requests can stream intermediate JSON-RPC notifications over SSE when the
  > connector asks for `text/event-stream`; a final JSON-RPC response closes the stream."
  >
  > "**Connector GET not supported**: `/v1/mcp` accepts POST requests for MCP JSON-RPC traffic. GET requests
  > do not provide an SSE stream."
- Proxies (`plugins/deploy/troubleshooting`): "**Streaming breaks behind proxies:** Ensure your load balancer
  or CDN allows server-sent events or streaming HTTP responses without buffering."
- Docs' Python example uses `FastMCP(..., stateless_http=True, json_response=True)` and, behind an HTTPS
  tunnel, tells you to "append your tunnel's exact hostname to allowed_hosts" and "Keep DNS-rebinding
  protection enabled; other hostnames must stay rejected."

---

## 4. Authentication modes, OAuth metadata, redirect URIs

**Answer.** The UI offers exactly three modes: **OAuth**, **No authentication**, **OAuth or no authentication**
(mixed, per-tool `securitySchemes`). ChatGPT **cannot send a static API key, bearer token or custom header**.
OAuth is MCP-spec OAuth 2.1: authorization-code + PKCE `S256` (mandatory), with client identity by, in order,
static/predefined client credentials entered by the creator, else **CIMD** (Client ID Metadata Documents;
`none` or `private_key_jwt`), else **DCR**. Server must publish **RFC 9728** protected-resource metadata at
`/.well-known/oauth-protected-resource` (or point to it from `WWW-Authenticate` on 401) and the authorization
server must publish **RFC 8414** (`/.well-known/oauth-authorization-server`) or OIDC discovery, with
`code_challenge_methods_supported` including `S256`. ChatGPT sends the `resource` parameter. Redirect URIs:
`https://chatgpt.com/connector/oauth/{callback_id}` (default), or the stable
`https://chatgpt.com/connector_platform_oauth_redirect` when the AS supports RFC 9207 issuer identification.
OpenAI additionally presents an OpenAI-managed **mTLS client certificate** on connections to MCP servers.

Quotes:

- `custom-mcp-server`:
  > "Authentication options include **OAuth**, **No authentication**, and **OAuth or no authentication**. For
  > OAuth, if static credentials are provided, then they will be used. Otherwise, ChatGPT can use Client ID
  > Metadata Documents when the authorization server advertises support and the app creator chooses CIMD. CIMD
  > supports public-client token exchange (`none`) and signed client assertion token exchange
  > (`private_key_jwt`). ChatGPT can also use DCR when configured."
  >
  > "Mixed authentication supports OAuth and no authentication. This means the initialize and list tools APIs
  > use no auth, and tools use OAuth or no auth based on the security schemes set on their tool metadata."
- `https://developers.openai.com/plugins/build/auth`:
  > "ChatGPT does **not** support machine-to-machine OAuth grants such as client credentials, service accounts,
  > or JWT bearer assertions, nor can it present custom API keys or customer-provided mTLS certificates."
  >
  > "You need an HTTPS endpoint such as `GET https://your-mcp.example.com/.well-known/oauth-protected-resource`
  > (or advertise the same URL in a `WWW-Authenticate` header on `401 Unauthorized` responses) so ChatGPT knows
  > where to fetch your metadata."
  >
  > "Your identity provider must expose one of the well-known discovery documents …: OAuth 2.0 metadata at
  > `https://auth.yourcompany.com/.well-known/oauth-authorization-server`; OpenID Connect metadata at
  > `https://auth.yourcompany.com/.well-known/openid-configuration`"
  >
  > "`code_challenge_methods_supported`: must include `S256`. MCP servers are unsupported when their
  > authorization server metadata omits this field or does not advertise `S256`"
  >
  > "`registration_endpoint`: include this when you support dynamic client registration (DCR) …"
  > "`client_id_metadata_document_supported`: set to `true` when you want ChatGPT to use CIMD … ChatGPT
  > prioritizes CIMD when it is available, but the plugin builder can choose DCR when both … are available."
  >
  > "If your authorization server does not meet the issuer identification requirements above, ChatGPT uses the
  > callback-ID-specific redirect URI `https://chatgpt.com/connector/oauth/{callback_id}`. If your
  > authorization server meets those requirements, ChatGPT uses the stable redirect URI
  > `https://chatgpt.com/connector_platform_oauth_redirect`." — "Copy the exact production redirect URI shown
  > in the MCP server's management page into your authorization server's allowlist."
  >
  > CIMD client ids: "the stable `https://chatgpt.com/oauth/client.json`; for other servers … the
  > callback-ID-specific `https://chatgpt.com/oauth/{callback_id}/client.json`."
  >
  > "Expect ChatGPT to append `resource=https%3A%2F%2Fyour-mcp.example.com` to both the authorization and
  > token requests."
  >
  > "When the MCP server uses DCR, ChatGPT calls your authorization server's `registration_endpoint` once for
  > the MCP server connection, receives a generated `client_id`, and reuses that client for the connection."
  >
  > "ChatGPT exchanges the authorization code for an access token and attaches it to subsequent MCP requests
  > (`Authorization: Bearer <token>`)."
  >
  > Per-tool schemes: "`noauth`: The tool is callable anonymously … `oauth2`: The tool needs an OAuth 2.0
  > access token"; "Triggering the tool-level OAuth flow requires both metadata (`securitySchemes` and the
  > resource metadata document) **and** runtime errors that carry `_meta["mcp/www_authenticate"]`."
  >
  > mTLS: "ChatGPT now presents an OpenAI-managed client certificate when establishing TLS connections to MCP
  > servers. … Verify the leaf certificate’s SAN `dnsName` is `mtls.prod.connectors.openai.com`." CA files:
  > `https://developers.openai.com/plugins/mtls/openai-root-ca.pem`,
  > `https://developers.openai.com/plugins/mtls/openai-connectors-mtls-ca.pem`.
- Refresh tokens (help 12584461): "If OAuth is configured without offline_access, ChatGPT may lose access after
  the original authorization expires because refresh-token renewal may be unavailable, and users may need to
  reauthenticate."
- OAuth through Secure MCP Tunnel (`secure-mcp-tunnels`): "OAuth discovery can travel through the tunnel path
  so the MCP server itself can remain private. … The authorization server itself is not automatically
  tunneled. If it is unreachable from the public internet and from the `tunnel-client` host, the OAuth flow
  can still fail even when the MCP server is reachable."
- The docs cite MCP authorization spec **2025-11-25** for auth and **2026-07-28** for authorization-response
  (`iss`) validation.

---

## 5. Tool-call behaviour: confirmation, annotations, remember, chaining

**Answer.**

- **Write actions require confirmation by default.** A tool is read-only only if it sets `readOnlyHint: true`;
  **a tool without the hint is treated as a write action.**
- The user **can remember approve/deny for a tool for the rest of the conversation**; a new conversation (and a
  refreshed/reloaded conversation, on later turns) asks again.
- Account-level app permission settings exist (Settings → Plugins → Permissions): *Always ask*, *Allow
  read-only tools*, *Allow low-risk tools*, *Allow all tools* (not in the standard account-wide selector;
  "Always allow" is not offered to managed-workspace members). ChatGPT may also **block** especially risky
  actions instead of prompting.
- `destructiveHint` / `openWorldHint`: documented as inputs to "confirmation and safety behavior" and to how
  the call is framed to the user; **no documented exact rule** maps them to prompt/no-prompt. Docs require all
  three hints to be set explicitly for published plugins.
- Multiple tools/apps can be used for one prompt, and the docs show sequenced calls; **no documented maximum
  number of tool calls per turn** was found.

Quotes:

- `custom-mcp-server`:
  > "Write actions by default require confirmation. Carefully review the tool input which will be sent to a
  > write action to ensure the behavior is as desired."
  >
  > "Read-only detection: We respect the `readOnlyHint` tool annotation … Tools without this hint are treated
  > as write actions."
  >
  > "You can choose to remember the approve or deny choice for a given tool for a conversation, which means it
  > will apply that choice for the rest of that conversation. … New conversations will prompt for confirmation
  > again. Refreshing the same conversation will also prompt for confirmation again on subsequent turns."
  >
  > "Inspect JSON tool payloads … For each tool call, expand the tool call details. Full JSON contents of the
  > tool input and output are available."
  >
  > Sequencing example: "First call `Repo.read_file` with `{ path: "…" }`. Then call `Repo.write_file` with the
  > modified content. Do not call other tools."
- `https://developers.openai.com/api/docs/mcp` (Risks and safety): "ChatGPT currently requires manual
  confirmation in any conversation before write actions can be taken."
- `plugins/build/mcp-server`: "Annotations help ChatGPT and Codex choose appropriate confirmation and safety
  behavior. They do not replace authorization, validation, or confirmation in your server."
- `plugins/reference` (Annotations table): `destructiveHint` — "Declare that the tool may delete or overwrite
  user data so the host knows to elicit explicit approval first."; `openWorldHint` — "Declare that the tool
  accesses the public internet or open-ended external entities…"; "These hints only influence how ChatGPT or
  Codex frames the tool call to the user; servers must still enforce their own authorization logic."
- Plugin guidelines: "`destructiveHint`: Use `false` for read-only tools. For writes, use `true` for
  potentially destructive or irreversible effects, such as deletion, overwriting, cancellation, access
  revocation, or irreversible sends … Being able to undo an action does not, by itself, justify setting
  `destructiveHint` to `false`." / "`openWorldHint`: … A tool confined to a bounded private account,
  workspace, or catalog may use `false`, even when externally hosted."
- Help center 20001495 ("Managing app permissions in ChatGPT", "Updated: 5 days ago"):
  > "Always ask: ChatGPT asks before reading app information or making changes. Allow read-only tools: ChatGPT
  > can read without asking but asks before making changes. Allow low-risk tools: ChatGPT automatically
  > approves low-risk actions. Higher-risk actions may require confirmation or be denied. … Allow all tools:
  > ChatGPT can perform supported actions without additional approval prompts. This option carries elevated
  > risk."
  >
  > "The standard account-wide and workspace-wide permission selectors do not offer Allow all tools. It may be
  > available for an individual app or connected account"
  >
  > Approval card controls: "Deny or Decline … Allow or Allow once … Allow low-risk actions … Always allow:
  > When offered for an eligible, explicitly connected personal account, allow supported future actions without
  > repeated prompts." — "Always allow is not offered as a persistent permission to managed-workspace members"
- ChatGPT release notes (help 6825453): "If you make no changes to your Plugins settings, the default
  permission setting is “Allow low-risk actions.”" (stated in the context of Health plugin connections).
- Help center 12584461: "Some especially risky actions may be blocked instead of being presented for
  approval." / "You can invoke multiple first-party and third-party apps in a single prompt (e.g., retrieve
  internal data and then create a ticket based on the result)."

Community-reported: a user relays that a support representative "could not tell whether the behavior was an
intentional 64-call ceiling or a confirmed regression" and several users report tool-enabled Chat turns
stopping after ~25–26 minutes (community.openai.com thread 1397358, Aug–Sept 2026). Not official.

---

## 6. Documented limits

**Answer.** For a **directly connected public endpoint** OpenAI documents **no** per-call timeout, response
size, tool-count or description-length limit that I could find. Limits that *are* documented:

| Limit | Value | Scope | Source |
|---|---|---|---|
| Request deadline | **120 seconds**, absolute; "progress notifications do not reset it" | Secure MCP Tunnel | `secure-mcp-tunnels` |
| Serialized request or response | **10 MiB** (10,485,760 bytes), per streaming notification and final response | Secure MCP Tunnel | same |
| MCP request rate | **600 requests/minute** (10/s sustained) per tunnel ID + calling app | Secure MCP Tunnel | same |
| Pending queue | 1,000 requests per tunnel | Secure MCP Tunnel | same |
| Tunnel count | 1,000 per workspace / Platform org | Secure MCP Tunnel | same |
| Distinct tool names | **1,000** ("Tool limit reached") | Workspace plugin with dynamic tools | `learn.chatgpt.com/docs/enterprise/apps-and-connectors` |
| Server `instructions` | "Keep the first 512 characters self-contained" | all | `custom-mcp-server`, `plugins/build/mcp-server` |
| Plugin metadata (public submission only) | display name ≤ 30, short description ≤ 30, long description ≤ 4,000 chars, ≤ 3 starter prompts of ≤ 128 chars | directory submission | `plugins/deploy/submission-errors` |
| MCP event webhook body | ≤ 256 KiB | MCP Events (server → ChatGPT webhooks) | `plugins/build/mcp-events` |

Quotes:

- `secure-mcp-tunnels`, Limits table: "Request deadline | 120 seconds | One absolute budget from when the
  request enters the hosted queue through final response delivery. Queue time consumes this budget, and
  progress notifications do not reset it." / "Serialized request or response | 10 MiB (10,485,760 bytes) |
  Applies to the complete serialized tunnel envelope … The service applies the limit to each streaming
  notification and final response." / "MCP request rate | 600 requests per minute (10 per second sustained)".
  "These limits are service protections, not throughput or latency guarantees."
- `learn.chatgpt.com/docs/enterprise/apps-and-connectors`: "At 1,000 distinct tool names, including tools
  that are off, the row shows **Tool limit reached**."
- `plugins/deploy/troubleshooting`: "**Slow responses:** Components feel sluggish when tool calls take longer
  than a few hundred milliseconds." (advice, not a limit)
- Server-side advice: "Apply timeouts and rate limits to expensive or externally visible tools."
- Client-supplied id for rate limiting: "`_meta["openai/subject"]` | Tool calls | string | Anonymized user id
  sent to MCP servers for the purposes of rate limiting and identification".

Community-reported (not official): "Currently the hard limit on any tool call is 1 minute." (community.openai.com
thread 1379834, 2026-04-27; author's staff status not verifiable from the page). Other 2025–2026 threads
describe ~60 s per call and connector-creation "Request timeout" errors.

For comparison only (Codex host, not ChatGPT web): `tool_timeout_sec` "Default: `60`",
`startup_timeout_sec` "Default: `10`" (`learn.chatgpt.com/docs/extend/mcp`).

---

## 7. MCP features supported or ignored

| Feature | Status for ChatGPT web | Evidence |
|---|---|---|
| `tools/list` refresh | **Snapshot.** Tools are discovered when the plugin is created; later changes need a manual **Refresh** (and a new conversation). Workspace plugins with "Use dynamic tools" discover tools per member connection. | official, high |
| `notifications/tools/list_changed` | Not mentioned anywhere in the docs. Through Secure MCP Tunnel there is no standalone GET SSE stream, so unsolicited server notifications have no path. Assume ignored. | unverified (absence) |
| Progress notifications | Tunnel forwards intermediate notifications over SSE during a POST, but they do not extend the 120 s deadline. Whether ChatGPT UI shows progress: not documented. | medium / unverified |
| Sampling | No mention in any fetched OpenAI doc. Assume unsupported. | unverified (absence) |
| Elicitation | Documented as usable ("Use MCP elicitation when the server needs structured information…"). For OpenAI-registered (hosted) connections form elicitation requires MCP **2026-07-28** with multi-round-trip requests (MRTR); "Extended forms" are "Supported*" on web = Work browser only. | official, medium |
| Resources | Used for UI templates (`ui://…`, `text/html;profile=mcp-app`) and file extensions; no doc says the model can browse arbitrary `resources/list` content. | medium |
| Prompts | No mention. Assume ignored. | unverified (absence) |
| `structuredContent` / `outputSchema` | Supported and recommended; return the same data as JSON text in `content` too. | official, high |
| Server `instructions` | Supported; first 512 chars matter most. | official, high |
| MCP tasks (long-running task primitive) | No mention in ChatGPT docs ("tasks" in the docs means ChatGPT scheduled/event tasks). | unverified (absence) |
| Session state | Examples run stateless (`stateless_http=True`, `json_response=True`); tunnel forwards `Mcp-Session-Id` and supports both stateful and MCP 2026-07-28 stateless channels. | official, medium |
| Client `_meta` | ChatGPT sends `openai/locale`, `openai/userAgent`, `openai/userLocation`, `openai/subject` (anonymized user id), `openai/session` (anonymized conversation id), `openai/organization` on tool calls. | official, high |

Quotes:

- `custom-mcp-server`: "**Manage tools:** In app settings there is a details page per app. Use that to toggle
  tools on or off and refresh apps to pull new tools, descriptions, and server instructions from the MCP
  server."
- `plugins/deploy/connect-chatgpt` ("Refresh metadata"): "After changing tool names, descriptions, schemas,
  annotations, authentication, or UI resources: 1. Deploy or restart the MCP server. 2. Open the connection at
  ChatGPT Plugins. 3. Select **Refresh**. 4. Confirm that the advertised metadata changed. 5. Start a new
  conversation and rerun the affected tests. This refresh flow applies to custom MCP servers connected directly
  in ChatGPT."
- Help center 12584461: "When Use dynamic tools is on, each connection discovers its own tools. … Otherwise,
  ChatGPT uses a shared snapshot of the available tools and inputs until an admin reviews and publishes an
  update." / "If the live app no longer matches the frozen snapshot, tool calls can error. Backward-compatible
  updates (for example, adding a new optional parameter) may continue to work." / "Error messages today do not
  include an auto-prompt to update"
- `plugins/build/mcp-server`: "Use MCP elicitation when the server needs structured information that was not
  provided in the original tool call. … Do not use it to collect secrets or bypass normal authentication."
- `github.com/openai/mcp-extensions/blob/main/docs/spec.md`: "**NOTE:** OpenAI-registered MCP servers require
  MCP `2026-07-28` or later with multi-round-trip requests (MRTR) for form elicitation. Direct MCP connections
  still support legacy forms." / "Web refers to the Work browser, excluding classic ChatGPT."
- `plugins/build/mcp-server` (tool results): "`structuredContent`: concise data the model can inspect and use
  in later calls. `content`: text or other MCP content that helps the model answer the user. `_meta`:
  client-specific data hidden from the model."
- `api/docs/mcp`: "Declare an output schema for each tool so clients can validate the result shape." / "In MCP,
  return this object as `structuredContent` and include the same value as a JSON-encoded string in the content
  array for compatibility."
- `plugins/reference`: "`_meta["openai/session"]` | Tool calls | string | Anonymized conversation id for
  correlating tool calls within the same ChatGPT session." — and: "Operation-phase `_meta["openai/userAgent"]`
  and `_meta["openai/userLocation"]` are hints only; servers should never rely on them for authorization
  decisions and must tolerate their absence."
- `tunnel-client` `docs/architecture.md`: "**Connector GET not supported**: `/v1/mcp` accepts POST requests
  for MCP JSON-RPC traffic. GET requests do not provide an SSE stream."

Community-reported: OpenAI_Support reply (2026-09-29, thread 1400778) — "MCP app tool definitions are also
stored as a frozen snapshot after approval."; same thread: an expired token's 401 with `WWW-Authenticate` did
not trigger re-auth, user saw "Mcp error: -32603: Internal error" until pressing Reconnect. Thread 1390256
(Aug–Oct 2026): custom tools unavailable on the 2nd turn until the app is `@`-selected again; support pointed
to "app selection applies to a single message".

---

## 8. `search` and `fetch` tools

**Answer.** Not required for ordinary chat use of a custom MCP server. They are required only to make a server
usable by **deep research** and **company knowledge** (read-only `search`/`fetch` with the compatibility
schema), and deep research never performs write actions.

Quotes:

- `custom-mcp-server`: "Custom MCP servers do not require `search`/`fetch` tools. Any tools your app exposes
  (including write actions) are available, subject to confirmation settings."
- Help center 12584461: "Are search and fetch tools required for connected servers? No. They are no longer
  required." / "if you use company knowledge, only apps with search/fetch functionality are included."
- `api/docs/mcp`: "To work with ChatGPT deep research and company knowledge, your MCP server should implement
  two read-only tools: `search` and `fetch`, using the compatibility schema…"
- `plugins/build/mcp-server`: "To make a plugin eligible as a company knowledge source, implement the standard
  `search` and `fetch` tool input schemas and mark other read-only tools with `readOnlyHint: true`."

---

## 9. Safety statements and feature changes

**Answer.** OpenAI labels custom MCP servers **"Elevated risk"**, says they are not verified by OpenAI, and
warns about prompt injection, data exfiltration through both read and write actions, over-broad tool
parameters, and model mistakes on write actions. Mitigations it names: trust the server *and its content*,
review every write confirmation, minimise who has access, server-side validation, human confirmation for
irreversible operations. **Lockdown Mode** blocks live external access and app write actions for personal and
self-serve Business accounts. I found **no current official statement that adding a custom MCP server turns
off Memory** (an older community-reported behaviour of the 2025 "developer mode" toggle); current docs say app
permissions are separate from Memory, and that memories may be shared with apps.

Quotes:

- `custom-mcp-server`: "Only connect to MCP servers you trust. An untrusted server may access or steal
  information shared through app use, or trick ChatGPT into using tools in unintended ways, including changing
  or deleting data." / "Incorrect write actions can inadvertently destroy, alter, or share data!"
- `api/docs/mcp` ("Risks and safety"):
  > "custom MCP servers are not developed or verified by OpenAI, and are third-party services"
  >
  > "Trusting a MCP’s developer does not make this safe. For this to be safe you need to trust _all content
  > that can be accessed within the MCP_."
  >
  > "It is possible for write actions to occur even if the MCP server has tagged the action as read only,
  > making it even more important that you trust the custom MCP server before deploying to ChatGPT."
  >
  > "**Any MCP server may receive sensitive data as part of querying** … potentially including sensitive data
  > the user may earlier have provided to ChatGPT."
  >
  > "Avoid putting any sensitive information in the JSON for your tools"
- `plugins/guides/security-privacy`: "Assume prompt injection and malicious inputs will reach your server.
  Check every input and keep audit logs." / "Validating all inputs server-side even if the model provided
  them. Requiring human confirmation for irreversible operations." / "Do not request the full conversation
  history, raw chat transcripts, or broad contextual fields “just in case.”" / "Tool responses must return
  only data that is directly relevant … Do not include diagnostic, telemetry, or internal identifiers—such as
  session IDs, trace IDs, request IDs, timestamps, or logging metadata—unless they are strictly required" (this
  is a requirement for published plugins; relevant because a `--resume` session id is exactly such an id).
- Help 20001062 ("Elevated Risk labels", "Updated: 6 days ago"): "The most common elevated risk that such
  labeled features have is prompt injection attacks."
- Help 20001061 ("Lockdown Mode", "Updated: 6 days ago"): "For personal accounts and self-serve ChatGPT
  Business accounts, Lockdown Mode blocks live access to external services and app write actions when those
  actions conflict with its security protections." / "Lockdown Mode does not change memory, file uploads…"
- Help 11487775 ("Connected apps in ChatGPT", "Updated: 4 days ago"): "If you have Memory turned on, when an
  app is responding to your requests, it may also leverage relevant information from memories" / "If you have
  Memory enabled in your settings, ChatGPT may remember relevant information accessed from the app" / "For
  ChatGPT Free, Plus, Go, and Pro users: OpenAI may use information accessed from apps to train our models if
  your “Improve the model for everyone” setting is on." / "App permissions are separate from … Memory,
  personalization, data retention".

Community-reported only (2025): "Plus/Pro CAN use custom MCP Connectors but ONLY in Developer Mode (No
Memory)"; an HN comment that developer mode "can't (currently) use your memory settings". Not confirmed by any
page fetched today.

---

## 10. Egress IP ranges / User-Agent

**Answer.** Yes for IPs, plus mTLS; no documented HTTP User-Agent.

- IP ranges: `https://openai.com/chatgpt-connectors.json` (fetched today: `creationTime`
  `2026-12-04T02:21:41`, 398 prefixes). Ranges change; fetch regularly.
- OpenAI-managed mTLS client certificate (SAN `mtls.prod.connectors.openai.com`) — see section 4.
- No official doc of an HTTP `User-Agent` string was found. `_meta["openai/userAgent"]` is a hint about the
  *end user's* client and "best-effort". A community thread title mentions `openai-mcp/1.0.0`
  (community-reported, unverified).
- **Neither applies when using Secure MCP Tunnel**: the server is called by the local `tunnel-client`, not by
  an OpenAI IP.

Quotes:

- `https://developers.openai.com/api/docs/guides/ip-addresses`: "ChatGPT integrations | Plugins, connectors,
  GPT Actions, and agentic commerce | [ChatGPT connectors]" → `https://openai.com/chatgpt-connectors.json`;
  "Each JSON file includes a `creationTime` and a `prefixes` array. The ranges can change as OpenAI
  infrastructure changes. Fetch the relevant file regularly and update your allowlist automatically." / "An IP
  allowlist identifies traffic from an OpenAI-operated network, not a specific user or workspace, and does not
  replace request authentication or authorization".
- `plugins/build/auth`: "ChatGPT presents an OpenAI-managed client certificate when connecting to MCP servers,
  so you can verify the client at the transport layer with mTLS. You can also allowlist ChatGPT’s published
  egress IP ranges."

---

## Open questions / could not verify

1. **Can a Plus or Pro personal account call write tools of a custom MCP server?** Help center says no (Pro:
   read/fetch; Plus not mentioned); pricing page says "Developer mode (beta): Yes" for both; dev docs say
   read+write with no plan list. Must be tested on the real account (a tool without `readOnlyHint` either
   appears and prompts, or is hidden/blocked).
2. **Per-tool-call timeout for a direct public HTTPS endpoint.** Not documented. Community says ~60 s. Only the
   tunnel's 120 s absolute deadline is official.
3. **Maximum tool-result size seen by the model** (tokens/characters). Not documented; only the tunnel's
   10 MiB transport envelope.
4. **Maximum tool calls per turn / turn duration.** Not documented (community: possible 64-call ceiling,
   ~25-minute turn stops).
5. **Does ChatGPT honour `notifications/tools/list_changed`, progress, sampling, prompts, MCP tasks?** No
   official statement; treated as unsupported.
6. **Exact effect of `destructiveHint` / `openWorldHint` on prompts**, and what counts as "low-risk" under
   "Allow low-risk tools". Not specified.
7. **Whether a custom-MCP plugin works in classic Chat as well as Work for a personal account.** Docs say
   "After installation, Chat and Work can use those tools" (learn.chatgpt.com) but the quickstart tests in
   Work and a Sept 2026 community post claimed Work lacked custom MCP before the plugin route existed.
8. **Whether a personal ChatGPT account can actually select a Secure MCP Tunnel** (docs say "For personal
   accounts, use the personal Platform organization that belongs to that account" but also require the tunnel
   to be associated with the target ChatGPT workspace). A community thread (1402909) reports creation failures
   via both tunnel and public HTTPS; not investigated.
9. **Whether Memory is disabled in chats that use a custom MCP plugin.** No current official statement.
10. **HTTP User-Agent of ChatGPT's MCP client.** Not documented.
11. **Which MCP protocol version ChatGPT negotiates** with a direct custom server (docs reference 2025-06-18,
    2025-11-25 and 2026-07-28 in different places).

---

## Implications for the bridge design

1. **Pick the connection path first; it changes the limits.**
   - *Secure MCP Tunnel* (official, outbound-only, `tunnel-client` v0.0.22 has a linux-amd64 build, forwards
     to `http://127.0.0.1:<port>/mcp`): no public hostname, no TLS to manage, OpenAI IP allow-list and mTLS
     are moot. Costs: needs an OpenAI Platform organization, a `tunnel_id` and a runtime API key
     (`CONTROL_PLANE_API_KEY`) stored on the box; hard **120 s** per request including queue time; POST-only
     (no server-initiated stream); the tunnel must be associated with the ChatGPT workspace.
   - *Own outbound tunnel to a public HTTPS hostname*: no documented deadline but community reports ~60 s; add
     OpenAI mTLS client-cert verification and/or the `chatgpt-connectors.json` IP allow-list at the edge, and
     make sure the edge does not buffer SSE.
2. **No tool call may block on Claude Code.** A `claude -p` turn can take minutes; the budget is ≤ 60 s
   (assume) and never more than 120 s. Design tools as *start/continue a turn → returns a job id immediately*
   and *poll/wait for result with a bounded wait (≈ 25–45 s) → returns status, partial output, or final
   result*. Do not rely on progress notifications to keep a call alive (explicitly "do not reset" the tunnel
   deadline). Make "start" idempotent (client-supplied or server-returned turn id) because a timed-out call may
   be retried by the model.
3. **Authentication: there is no "paste a bearer token" option.** Choices are *No authentication* or *OAuth
   2.1* (PKCE S256, RFC 9728 metadata on the MCP server, RFC 8414/OIDC metadata on an authorization server,
   CIMD or DCR or static client credentials, redirect URI `https://chatgpt.com/connector/oauth/{callback_id}`
   or the stable `…/connector_platform_oauth_redirect`). With a public hostname, "No authentication" is not
   acceptable for a server that runs code → implement or front with OAuth (and remember the authorization
   server must itself be publicly reachable, even with the OpenAI tunnel). With Secure MCP Tunnel, access is
   already scoped by workspace/organization association, so "No authentication" may be defensible for a
   single-user lab, but that is a design decision, not something the docs bless.
4. **Annotate every tool with all three hints.** Status/read tools: `readOnlyHint: true` (no prompt under
   "Allow read-only tools"). Anything that makes Claude Code act: `readOnlyHint: false` — expect a confirmation
   per call unless the user chooses "remember for this conversation"; the choice resets in each new
   conversation. Do not mislabel a write tool as read-only to avoid prompts (docs call this out as the exact
   attack the model is built to distrust). Keep the number of write-tool calls per user request small so the
   confirmation cost is tolerable.
5. **Plan risk is the biggest unknown.** If the ChatGPT account is Plus/Pro, the help center says write tools
   are not available. Verify on day one with a two-tool stub (one read-only, one not) before building anything
   else; if write tools are unavailable the design needs a Business workspace (owner/admin role).
6. **Freeze the tool surface.** The tool list is a snapshot refreshed only by hand (Plugins → Refresh, then a
   new conversation). Expose a small, stable, generic set of tools with backward-compatible schemas; never
   depend on `list_changed`, per-conversation dynamic tools, sampling, prompts or MCP tasks. Treat elicitation
   as unavailable unless tested (hosted connections need MCP 2026-07-28 + MRTR for forms).
7. **Conversation → Claude session mapping.** ChatGPT sends `_meta["openai/session"]` (anonymized conversation
   id) and `_meta["openai/subject"]` on tool calls. Usable as a *hint* to pick the per-conversation config
   directory / `--resume` id, but the docs say such `_meta` hints must not be relied on for authorization and
   may be absent — so also return an explicit opaque handle from "start" and accept it on later calls.
8. **Expect the user to `@`-mention the plugin on every message that needs a tool call** ("App selection
   applies to the message where you use it"). Put the workflow contract (call order, polling rule, how to
   reuse the handle) in the first 512 characters of the server `instructions` and in tool descriptions
   ("Use this when…").
9. **Results:** return both `structuredContent` (with an `outputSchema`) and the same JSON as text in
   `content`; keep results compact and paginate/truncate long Claude output server-side (no documented model
   budget; 10 MiB transport cap on the tunnel). Never put credentials, the OAuth credentials file content or
   host details in tool results or tool schemas.
10. **Two-way prompt-injection boundary.** Everything ChatGPT sends is model-generated and possibly injected
    (validate inputs, keep the bubblewrap sandbox as the real control, keep an audit log); everything Claude
    Code returns (file contents, web content) re-enters ChatGPT's context as untrusted text and could steer
    further write-tool calls — the per-call confirmation is the user's only review point, so make tool
    arguments human-readable.
11. **Transport details:** Streamable HTTP at `/mcp`, stateless + JSON responses work with every documented
    path (`stateless_http=True`, `json_response=True` in the docs' FastMCP example; tunnel is POST-only). If a
    public hostname is used, add it to the SDK's allowed hosts and keep DNS-rebinding protection on while
    binding to 127.0.0.1.
