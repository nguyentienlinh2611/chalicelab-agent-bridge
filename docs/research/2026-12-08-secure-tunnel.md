# Reaching a localhost MCP server from ChatGPT: OpenAI Secure MCP Tunnel and outbound-only alternatives

Verified on 2026-12-08

All quotes below are verbatim from pages fetched on 2026-12-08. Where a page shows a date or version, it is recorded next to the URL. Confidence labels: **high** = quoted from an official page fetched today; **medium** = official but indirect or older; **low** = community-reported; **unverified** = could not confirm.

Short version:

- **"Secure MCP Tunnel" is a real OpenAI product.** It has an official guide, an official engineering blog post, an open-source client (`openai/tunnel-client`, Apache-2.0, v0.0.22 released 2026-12-02), and it is named in the ChatGPT "Add custom MCP server" flow.
- It is outbound-only (long-poll to `api.openai.com:443`), needs no domain and no third-party vendor, and can launch a stdio MCP server or forward to an HTTP one.
- **It imposes a hard 120-second absolute deadline per MCP request**, which progress notifications do not extend. Cloudflare's proxy has a comparable 125-second read timeout. Either way the bridge cannot hold a tool call open for a whole Claude Code turn.
- **Which ChatGPT plans may add a custom MCP server with write tools is the largest unresolved item.** The help center says Business and Enterprise/Edu; Pro gets read/fetch only; Plus/Go/Free are not addressed.

---

## 1. Does OpenAI offer a "Secure MCP Tunnel"?

**Yes. Confidence: high** (existence, mechanism, setup, auth). **Plan availability for personal ChatGPT plans: unverified.**

### Official sources

| Source | URL | Date shown |
| --- | --- | --- |
| Guide "Secure MCP Tunnel" | https://developers.openai.com/api/docs/guides/secure-mcp-tunnels (Markdown: append `.md`) | no date on page |
| Blog "Making private MCP servers reachable without making them public" | https://developers.openai.com/blog/connect-private-mcp-servers-to-openai-products | Jun 26, 2026 |
| Client repository | https://github.com/openai/tunnel-client | created 2025-12-10, last push 2026-12-03, Apache-2.0, Go; latest release v0.0.22 published 2026-12-02 |
| Guide "Add custom MCP server" | https://developers.openai.com/api/docs/guides/custom-mcp-server (the old `/guides/developer-mode` URL redirects here) | no date |
| Guide "Connect and test your plugin" | https://developers.openai.com/plugins/deploy/connect-chatgpt | no date |
| Help center "Connecting custom MCP servers in ChatGPT" | https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt | "Updated: 5 days ago" |
| Guide "MCP servers" (Responses API) | https://developers.openai.com/api/docs/guides/tools-connectors-mcp | no date |

### What it is

> "Secure MCP Tunnel lets you connect private MCP servers to supported OpenAI products without opening inbound firewall ports or exposing those servers to the public internet. Run `tunnel-client` inside the network that can already reach your MCP server; it opens an outbound HTTPS path to OpenAI, pulls queued MCP work, forwards requests locally, and returns responses through the same tunnel."

> "An MCP tunnel is an outbound-only connection from a host inside your network to an OpenAI-hosted MCP endpoint. Use it when your MCP server is private, on-premises, or behind a firewall, but ChatGPT, Codex, the Responses API, or another supported OpenAI surface still needs to call it."

> "`tunnel-client` long-polls for queued work, forwards each `JSON-RPC` request to the private MCP server, and posts the response back through the tunnel."

> "The private MCP server does not need a public listener. [...] When a connector asks for streamed results, the tunnel path can forward intermediate server-sent events."

Use cases listed include a developer machine:

> "Your MCP server runs on a private network, on-premises, on a developer machine, or behind existing access controls."

The help center confirms the pairing with ChatGPT:

> "Can I connect to a local MCP server? Not directly. ChatGPT connects to remote MCP servers. If your MCP server runs on a private network, on-premises, or on a developer machine, use Secure MCP Tunnel to connect it to supported OpenAI products without exposing the server to the public internet."

### Network requirements

> "`tunnel-client` does not need inbound internet access. It needs outbound HTTPS to OpenAI and local reachability to the private MCP server"

| From | To | Used for |
| --- | --- | --- |
| Host running `tunnel-client` | `api.openai.com:443` over HTTPS on `/v1/tunnel/*` | Default polling and response posting |
| Host running `tunnel-client` | `mtls.api.openai.com:443` | When control-plane mTLS is configured |
| Host running `tunnel-client` | The configured stdio command or MCP server URL | Forwarding MCP requests |

### Limits (critical for the bridge)

From the guide's "Limits" table:

| Limit | Default |
| --- | --- |
| MCP request rate | 600 requests per minute (10 per second sustained) |
| Serialized request or response | 10 MiB (10,485,760 bytes) |
| **Request deadline** | **120 seconds** — "One absolute budget from when the request enters the hosted queue through final response delivery. Queue time consumes this budget, and progress notifications do not reset it." |
| Pending queue | 1,000 requests per tunnel |
| Tunnel count | 1,000 per ChatGPT workspace; 1,000 per Platform organization |

The repository's `docs/connectors.md` restates it:

> "The local MCP connection has a default 10-minute safety ceiling. This local ceiling does not extend the hosted 120-second request deadline, and progress notifications do not reset that deadline. Tools must return their final response within the hosted deadline."

### How it is set up

Prerequisites (guide, "Before you start"):

> "A `tunnel_id` from Platform tunnel settings. A runtime API key for `tunnel-client`. An MCP server that `tunnel-client` can reach over stdio or HTTP from inside your network."

Client commands (guide, "Set up tunnel-client"):

```bash
export CONTROL_PLANE_API_KEY="sk-..."

tunnel-client init \
  --sample sample_mcp_stdio_local \
  --profile local-stdio \
  --tunnel-id tunnel_0123456789abcdef0123456789abcdef \
  --mcp-command "python /path/to/server.py"

tunnel-client doctor --profile local-stdio --explain
tunnel-client run --profile local-stdio
```

> "For an HTTP MCP server, use `--mcp-server-url https://mcp.internal.example.com/mcp` instead of `--mcp-command`."

> "Keep `tunnel-client run ...` healthy while you create or test the app. App discovery and MCP tool calls depend on the running client."

ChatGPT side (guide, "Connect from ChatGPT"):

> "Go to ChatGPT Plugins, select the plus button, then **Add custom MCP server**, and choose **Tunnel** under **Connection**. Select an available tunnel when ChatGPT lists it, or paste a valid `tunnel_id` if you already have one. Configure authentication, review the risk warning, and select **I understand and want to continue**, then **Create as a plugin**."

Tunnel/workspace association:

> "For personal accounts, use the personal Platform organization that belongs to that account. [...] A tunnel associated only with a personal Platform organization doesn't automatically appear in an Enterprise/Edu workspace."

Deployment patterns named by the guide: Kubernetes sidecar, dedicated Kubernetes deployment, "VM or systemd service". The repository's `docs/deployment/systemd-vm.md` shows a **system-level** unit (`/etc/systemd/system/tunnel-client.service`, `sudo systemctl ...`). The README's macOS section says "start the service as your logged-in user, without `sudo`". No Linux user-level unit is documented.

Local observability: "`tunnel-client` exposes `/healthz`, `/readyz`, `/metrics`, and a local admin UI at `/ui`." and "The admin UI is loopback-only by default."

Observed locally today (not from docs): the release asset `tunnel-client-runtime-v0.0.22-linux-amd64.zip` downloads without authentication, its SHA-256 matches `SHA256SUMS.txt` (`4160aa11…94ac5`), and it contains one statically linked x86-64 ELF Go binary (`tunnel-client-runtime`, 23 MB). **I did not execute it** (the session's permission layer declined running a downloaded binary), so the CLI behaviour above rests on documentation only.

### How authentication works

Two separate layers:

1. **tunnel-client → OpenAI control plane**: a Platform runtime API key with RBAC permission.
   > "Creating or editing a tunnel requires Tunnels **Read** + **Manage**. Running `tunnel-client` or selecting the tunnel while creating an app requires Tunnels **Read** + **Use**."

   `docs/end-user-guide.md`: "When creating `CONTROL_PLANE_API_KEY` in Platform Runtime API keys, choose **Restricted** and select Tunnels **Read** + **Use**. Do not use **All** or swap in an admin key for the long-lived daemon."

2. **ChatGPT → your MCP server**: the same options as any custom MCP server. From "Add custom MCP server":
   > "Authentication options include **OAuth**, **No authentication**, and **OAuth or no authentication**."

   OAuth through the tunnel (guide, "OAuth"):
   > "OAuth discovery can travel through the tunnel path so the MCP server itself can remain private. [...] The authorization server itself is not automatically tunneled. If it is unreachable from the public internet and from the `tunnel-client` host, the OAuth flow can still fail even when the MCP server is reachable."

   `docs/connectors.md`: "The connector's inbound `Authorization` header is forwarded to the MCP server."

Access control to the tunnel itself is by OpenAI identity, not a public URL:

> "Tunnel access follows the existing organization and workspace context instead of introducing a separate public ingress path."

### Plan availability

- The tunnel guide states no ChatGPT plan requirement. It says: "Adding and using custom MCP servers in ChatGPT remains subject to workspace permissions and security restrictions."
- The help center (updated about 2026-12-03) says:
  > "Custom MCP server connections and full MCP support are available for ChatGPT Business and Enterprise/Edu customers on ChatGPT web."

  > "Pro users can build apps using the Apps SDK. Full MCP is only available to Business and Enterprise/Edu users, currently. Pro users can connect custom MCP servers with read/fetch permissions."

  > "In the current Plugins experience, add a custom MCP server directly from Plugins. You don't need to turn on Developer Mode first."

  The article does not mention Plus, Go or Free.
- **Community-reported (low confidence):** in an OpenAI Developer Community thread (posts dated 2026-09-30 to 2026-10-02, https://community.openai.com/t/developer-mode-missing-and-mcp-app-creation-unavailable-across-multiple-chatgpt-accounts/1402294) OpenAI staff wrote "developer mode is no longer an explicit mode and everyone should have that functionality available to them!" and diagnosed a Plus user's failure as `tunnel_client_not_seen`. A feature request dated 2026-11-19 (https://community.openai.com/t/feature-request-enable-custom-mcp-server-connections-for-individual-chatgpt-plans/1418205) says "custom MCP connectivity in ChatGPT is currently restricted by subscription tier". These contradict each other.
- No price for the tunnel is stated on any page I fetched.

### Explicit non-goals

> "Secure MCP Tunnel supports private MCP connections, including custom MCP server testing. It does not support public plugin submission or distribution."

### Not relevant but found

The release also ships a `tunnel-client-runtime-cloudflared` flavour: "Supported release distributions include a pinned `cloudflared` executable next to `tunnel-client`. Use this mode when a pre-provisioned, remotely managed Cloudflare Tunnel token is available" (`docs/deployment/cloudflared.md`). This is an optional companion, not required for the default long-poll path.

### Queries and pages checked for question 1

Searches: `OpenAI "Secure MCP Tunnel" ChatGPT connector private network`; `OpenAI ChatGPT MCP tunnel on-premises connector agent private MCP server` (restricted to openai.com domains); `ChatGPT "Add custom MCP server" plugins Plus Pro plan availability write tools developer mode 2026`; `help.openai.com plugins ChatGPT "custom MCP" Plus Pro Go Free plans ...`.

Pages fetched: the seven in the table above, plus `developers.openai.com/llms.txt`, `developers.openai.com/plugins/llms.txt`, `learn.chatgpt.com/llms.txt`, `learn.chatgpt.com/docs/extend/mcp`, `learn.chatgpt.com/docs/plugins`, `learn.chatgpt.com/docs/build-plugins`, `developers.openai.com/plugins/quickstart`, `developers.openai.com/plugins/build/auth`, `developers.openai.com/plugins/build/mcp-server`, `developers.openai.com/plugins/deploy/submission`, `developers.openai.com/api/docs/guides/rbac`, `developers.openai.com/api/docs/guides/ip-addresses`, ChatGPT release notes (help article 6825453) and ChatGPT Business release notes (11391654) — neither release-notes page contains the word "tunnel" — and the tunnel-client repository files `README.md`, `docs/onboarding.md`, `docs/connectors.md`, `docs/protocol.md`, `docs/architecture.md`, `docs/permissions.md`, `docs/end-user-guide.md`, `docs/deployment/systemd-vm.md`, `docs/deployment/cloudflared.md`.

---

## 2. Cloudflare Tunnel (cloudflared)

**Confidence: high**, except "runs unprivileged", which is **medium**.

Sources: https://developers.cloudflare.com/tunnel/ (dateModified 2026-11-18), `/tunnel/get-started/` (2026-12-03), `/tunnel/get-started/quick-tunnels/` (2026-12-03), `/tunnel/features/locally-managed-tunnels/as-a-service/linux/` (2026-09-11), `/tunnel/configuration/`, `/tunnel/troubleshooting/` (2026-12-03), `/fundamentals/reference/connection-limits/` (2026-12-06), `/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/` (2026-07-23).

**Outbound-only: yes.**

> "Cloudflare Tunnel connects your infrastructure to Cloudflare through an outbound-only, post-quantum encrypted connection. [...] No open inbound ports. No public IPs. No attack surface."

> "`cloudflared` connects outbound to Cloudflare on port `7844`. Your firewall must allow egress to the following destinations. Block all ingress traffic for a positive security model"

**Free plan: yes.** The overview page carries the badge "Available on all plans". Zero Trust onboarding: "If you chose the **Zero Trust Free plan**, this step is still needed but you will not be charged." (a payment method is requested).

**Needs a domain on Cloudflare: yes for a named tunnel that publishes a hostname.**

> "A domain on Cloudflare (required to publish applications)"

**Quick tunnels vs named tunnels.**

> "Quick Tunnels create a temporary `trycloudflare.com` URL for a local service. You do not need a Cloudflare account or domain."

Limitations list, verbatim:

> "Quick Tunnels have no uptime guarantee. Each Quick Tunnel supports up to 200 in-flight requests. Additional requests return a `429` response. Quick Tunnels do not support Server-Sent Events (SSE). Email authentication requires an interactive browser session. It does not support non-interactive clients. The hostname changes each time you create a Quick Tunnel."

Quick tunnels are therefore unusable for a ChatGPT connector (no SSE, changing hostname, no machine auth).

**Runs without root: medium.** Cloudflare documents the *service install* as privileged:

> "Installing the `cloudflared` systemd service on Linux typically requires elevated privileges."

The same get-started page documents a foreground run with only a token (`cf tunnels run --token <TUNNEL_TOKEN>`; Docker: `docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token <TUNNEL_TOKEN>`), and the downloads page offers a standalone Linux binary. No page states "no root required" for the foreground run, and no user-level systemd unit is documented; a `systemd --user` unit wrapping `cloudflared tunnel run --token …` is an inference from these facts, not a documented path.

**Long-lived HTTP / SSE.** Two layers apply to a published hostname:

> "When using Cloudflare Tunnel with **published applications** (proxied DNS records), both timeout layers apply to the same request [...] **When both layers apply, the shorter timeout takes precedence.**"

| Type | Limit (seconds) | Status at limit | Configurable |
| --- | --- | --- | --- |
| Proxy Read Timeout | 125 | 524 | Yes, for Enterprise zones |
| Proxy Write Timeout | 30 | 524 | No |
| Proxy Idle Timeout | 900 | 520 | No |
| Connection Keep-Alive HTTP/1.1 (client side) | 400 | TCP connection closed | No |

> "Error `524` indicates that Cloudflare successfully connected to the origin web server, but the origin did not provide an HTTP response before the default 125 seconds Proxy Read Timeout."

> "Implement status polling of large HTTP processes to avoid hitting this error."

Streaming:

> "Proxied traffic through Cloudflare Tunnel is buffered by default unless the origin server includes the `Content-Type: text/event-stream` response header. This header tells `cloudflared` to stream data as it arrives instead of buffering the entire response."

---

## 3. Cloudflare Access in front of a self-hosted MCP server, with ChatGPT completing OAuth

**Confidence: medium.** Cloudflare documents the mechanism (high); neither Cloudflare nor OpenAI documents ChatGPT against it. No Cloudflare page I fetched contains the words "ChatGPT" or "OpenAI"; the only client walkthroughs are Claude, Workers AI Playground and MCP Inspector.

Source: "Managed OAuth", https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/managed-oauth/ (dateModified 2026-11-03).

> "When you protect an application with Cloudflare Access, by default non-browser clients — such as CLIs, AI agents, SDKs, and scripts — cannot complete the browser-based login redirect. They receive a `302` redirect with no usable token or authorization endpoint. Managed OAuth solves this by turning Access into a standard OAuth 2.0 authorization server for your application. Access enforces the same policies as a browser login, and your origin sees no difference."

Prerequisites: "A self-hosted Access application, MCP server application, or MCP server portal" and "An OAuth client that supports RFC 8707".

Flow:

> "When managed OAuth is enabled, Access returns a `401` response instead of a `302` redirect to non-browser clients. The `401` includes a `WWW-Authenticate` header that points the client to Access's OAuth discovery metadata."

> "This endpoint conforms to RFC 8414 and RFC 9728 and returns the authorization and token endpoint URLs for the application."

Client registration is dynamic (DCR) with a redirect allowlist:

> "**Allowed redirect URIs**: Redirect URIs allowed for dynamically registered clients. HTTP and HTTPS paths may end in `/*` to match all sub-paths"

Token type and what reaches the origin:

> "Managed OAuth issues **opaque** access tokens (for example, `oauth:CvNoo...`), not JSON Web Tokens (JWTs). [...] When a client presents an opaque token to your application, Cloudflare resolves the token into the user's identity on the backend and forwards a signed assertion to your origin. From your origin's perspective, the request looks the same as a browser-authenticated request."

Default lifetimes: "short **Access token lifetime** (default 15 minutes) in conjunction with a longer **Grant session duration**".

### What the origin must validate

> "Use this flow for MCP servers served through Cloudflare in the same account as your Zero Trust organization. The MCP server must validate the Access JWT sent in the `Cf-Access-Jwt-Assertion` header."

From "Validate JWTs" (https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/, 2026-11-17):

> "The public key for the signing key pair is located at `https://<your-team-name>.cloudflareaccess.com/cdn-cgi/access/certs`"

> "By default, Access rotates the signing key every 6 weeks. [...] Previous keys remain valid for 7 days after rotation"

> "confirm that `iss` matches your expected team domain (`https://<your-team-name>.cloudflareaccess.com`). [...] Also confirm that `aud` contains your application's AUD tag, `exp` is in the future, and `nbf` is not in the future. A valid signature alone does not establish that the token is valid for your application."

> "match the `kid` value in the JWT to the corresponding certificate in `public_certs`."

Checklist for the origin: RS256 signature against the team's JWKS (select key by `kid`, refetch on unknown `kid`), `iss`, `aud` contains the application AUD tag, `exp`, `nbf`. Optionally also pin the `email` claim to the single allowed user.

`cloudflared` can do the same check before proxying (origin parameter `access`, "Protect with Access"):

> "Requires `cloudflared` to validate the Cloudflare Access JWT prior to proxying traffic to your origin."

Caveats in the docs:

> "If you run your own OAuth server behind an Access application and rely on your own `WWW-Authenticate` headers, do not enable this feature. Enabling managed OAuth replaces the `401` response behavior on the protected application."

> "We recommend creating an Access application before setting up the tunnel route. If you do not have an Access application in place, the published application will be available to anyone on the Internet."

### What ChatGPT needs, from OpenAI's side

From https://developers.openai.com/plugins/build/auth:

- Protected resource metadata (RFC 9728) or a `WWW-Authenticate` challenge; authorization server metadata (RFC 8414 or OIDC discovery); authorization code + PKCE `S256`; CIMD or DCR or a predefined client.
- "Expect ChatGPT to append `resource=https%3A%2F%2Fyour-mcp.example.com` to both the authorization and token requests." (this is the RFC 8707 parameter Cloudflare requires)
- Redirect URIs to allowlist: "ChatGPT uses the callback-ID-specific redirect URI `https://chatgpt.com/connector/oauth/{callback_id}`" or, when the authorization server supports RFC 9207 issuer identification, "the stable redirect URI `https://chatgpt.com/connector_platform_oauth_redirect`."
- "ChatGPT does **not** support machine-to-machine OAuth grants such as client credentials, service accounts, or JWT bearer assertions, nor can it present custom API keys or customer-provided mTLS certificates."

On paper the two fit (DCR + RFC 8414/9728 + PKCE + `resource`). **Nobody documents the combination end to end**, so it must be tested: whether Access metadata advertises `code_challenge_methods_supported: ["S256"]`, whether `iss` is returned, and which of the two redirect URIs has to be allowlisted.

### MCP server portals

Source: https://developers.cloudflare.com/cloudflare-one/access-controls/ai-controls/mcp-portals/ (2026-11-05). A portal aggregates several MCP servers behind one `/mcp` endpoint with managed OAuth. It adds its own cap, from Account limits: "Upstream MCP tool call timeout | 60 seconds (not configurable)". For one server and one user a portal adds a stricter timeout and built-in extra tools without a benefit over a plain self-hosted Access application.

### "Access for SaaS" variant

"Secure MCP servers" (2026-12-07) describes a second model where "the MCP server implements the OAuth authorization code flow against Cloudflare Access" as an OIDC provider. That requires the origin to be its own OAuth authorization server towards ChatGPT; it is more code than Managed OAuth for this use case.

---

## 4. Tailscale Funnel

**Confidence: high** for mechanism and limits; **medium** for the root question.

Source: https://tailscale.com/docs/features/tailscale-funnel (redirect target of `/kb/1223/funnel`; "Last validated: Jan 20, 2026"); CLI reference https://tailscale.com/docs/reference/tailscale-cli/funnel; https://tailscale.com/docs/concepts/userspace-networking ("Last validated: Nov 12, 2025").

- **Status and plans:** "Tailscale Funnel is currently in beta." / "Tailscale Funnel is available for all plans."
- **Direction:** traffic arrives over the node's existing Tailscale connection; no inbound port on the device is described.
  > "When someone uses your Funnel URL, their device sends a request to the Funnel relay server. After receiving the request, the Funnel relay server will establish a TCP proxy to your device using Tailscale."

  > "These DNS servers respond with the IP address of a Funnel relay server, not your device's IP address."
- **TLS terminates on the device**, not at the relay: "Funnel relay servers do not decrypt the traffic between public devices and your device." So there is no edge that can inspect or authenticate HTTP.
- **Hostname:** "Funnel can only use DNS names in your tailnet's domain (`tailnet-name.ts.net`)." Custom domains are not offered on this page.
- **Ports:** "Funnel can only listen on ports `443`, `8443`, and `10000`."
- **Limits:** "Funnel only works over TLS-encrypted connections." / "Traffic sent over a Funnel is subject to non-configurable bandwidth limits." No number is published. No HTTP timeout is documented.
- **Requirements:** "Tailscale v1.38.3 or later. MagicDNS enabled for your tailnet. HTTPS enabled and valid HTTPS certificates for your tailnet. A funnel node attribute in your tailnet policy file."
- **Authentication:** none at the Funnel layer. "You can use it to share a local service, like a web app, for anyone to access—even if they don't use Tailscale." / "If the most recent command to configure the port was funnel, then the port will be completely public." The origin has to authenticate every request itself (for ChatGPT that means the origin implements OAuth).
- **Root:** "Serving a file, directory, or Unix socket requires root. Forwarding a port does not require root." But the daemon itself: "The `tailscaled` daemon runs as root". Userspace networking mode exists ("lets you run Tailscale where you don't have access to create a VPN tunnel device"); the docs do not say whether an unprivileged `tailscaled --tun=userspace-networking` can serve Funnel. **Unverified.**

---

## 5. ngrok

**Confidence: high.**

Sources: https://ngrok.com/docs/gateway/api-gateway/mcp-gateway ("Expose an MCP Server to ChatGPT, Claude, Grok, and Cursor"), https://ngrok.com/docs/pricing-limits/free-plan-limits, https://ngrok.com/docs/gateway/agent/, https://ngrok.com/docs/gateway/traffic-policy/actions/oauth, `/jwt-validation`, https://ngrok.com/docs/gateway/agent/service, https://ngrok.com/docs/llms.txt. No dates shown.

- **Outbound-only: yes.** "It runs next to your service, dials out to ngrok's network over TLS on port 443, and traffic addressed to your endpoint travels back down that same connection." / "You don't open any inbound ports, change your firewall, or deploy anything."
- **Stable domain on the free plan: yes.** "Every account gets a stable domain, including free accounts. [...] Each account gets one persistent dev domain, such as `your-assigned-name.ngrok-free.app`" / "The URL is stable on every ngrok plan, including free".
- **Free plan quotas:** Data transfer out 1 GB / month; HTTP requests 20,000 / month; Traffic identities (OAuth/OIDC MAU) 3 / month; Online endpoints up to 3; Traffic policy rules 15 per policy. "Free endpoints have no timeout—they can stay online indefinitely." The free-tier interstitial applies to "`GET` requests that send a browser `User-Agent` header".
- **Edge authentication ChatGPT can satisfy:** ngrok's own guide says ChatGPT cannot send a header:
  > "ChatGPT and Claude.ai connectors take a URL and support OAuth, but don't let you add a header. For those, use a secret path while you test, and OAuth when real users rely on the server."

  > "ChatGPT can't send a bearer token, so give it your secret path URL, or set up OAuth."

  The edge options ngrok offers for such clients:
  1. **Secret path** — "A secret path is a shared secret, not an identity. Rotate it if it leaks, and don't use it for servers that touch production data."
  2. **IP category** — "ngrok maintains IP categories for major services, including Anthropic and OpenAI." with the warning "IP rules alone don't tell you which user is calling."
  3. **OAuth implemented in your MCP server**, with optional JWT validation at the edge: "Implement OAuth in your MCP server according to the MCP authorization spec. [...] ngrok forwards the OAuth discovery and token requests like any other request. If your identity provider issues JWTs, the JWT validation action can reject bad tokens at the edge".

  ngrok's own `oauth` Traffic Policy action is a browser cookie flow ("returns a redirect response that begins an authentication flow [...] Sets a session cookie"), not an MCP authorization server. So ngrok **does not** provide an edge OAuth that a ChatGPT connector can complete by itself; the origin (or an external IdP) must be the authorization server.
- **Root:** not needed for a foreground `ngrok http` per the tutorial (no privileged step shown). For service mode: "In most cases, installing ngrok as a service requires administrator privileges." On Linux "The ngrok agent creates a `systemd` unit file."
- **SSE:** the guide's transport table marks both "HTTP + SSE" and "Streamable HTTP" as working through ngrok. No per-request timeout is documented on the pages fetched.

---

## 6. Other options documented by OpenAI itself

**Confidence: high.**

1. **A public HTTPS proxy in front of the private server** (mentioned as the path for public distribution):
   > "If the MCP server must stay private, expose a public HTTPS proxy that forwards requests to it."
2. **A third-party development tunnel for testing** (`plugins/deploy/connect-chatgpt`):
   > "Use Secure MCP Tunnel to connect a private MCP server in ChatGPT without exposing the server to the public internet. A development tunnel or another HTTPS forwarding service can also provide an endpoint for local testing."
3. **Hosting the MCP server on ChatGPT Sites** (`learn.chatgpt.com/docs/extend/mcp`): "Use Plugin Creator to create and edit your plugin, and Sites to host its MCP server." Not applicable: the bridge must run next to Claude Code.
4. **Local Codex hosts connect directly, no tunnel** (`learn.chatgpt.com/docs/extend/mcp`):
   > "ChatGPT web uses remote MCP tools through plugins. [...] Local Codex clients can also connect directly to MCP servers and share their configuration."

   > "The ChatGPT desktop app, Codex CLI, and IDE extension support MCP servers and share MCP configuration for the same Codex host." Supported: "STDIO servers" and "Streamable HTTP servers" with "Bearer token authentication" or OAuth.

   This only helps if the client runs on a machine that can already reach the server; it does not serve ChatGPT on the web.
5. **Responses API with `tunnel_id`** — the same tunnel is usable from the API: "Pass the tunnel identifier as `tunnel_id` in the MCP tool definition."
6. **Network-level client identification for public endpoints** (`plugins/build/auth`): "ChatGPT presents an OpenAI-managed client certificate when connecting to MCP servers, so you can verify the client at the transport layer with mTLS. You can also allowlist ChatGPT's published egress IP ranges." Ranges: `https://openai.com/chatgpt-connectors.json` (from `api/docs/guides/ip-addresses`), with the caveat "An IP allowlist identifies traffic from an OpenAI-operated network, not a specific user or workspace".

I found no OpenAI-documented VPN, private link or peering option for ChatGPT connectors.

---

## 7. Recommendation matrix (single-user home lab, origin never directly exposed)

**Confidence: medium** (synthesis of the facts above; nothing here was tested end to end).

| | OpenAI Secure MCP Tunnel | Cloudflare Tunnel + Access Managed OAuth | ngrok (free) | Tailscale Funnel |
| --- | --- | --- | --- | --- |
| Outbound-only | Yes, HTTPS long-poll to `api.openai.com:443` | Yes, port 7844 to Cloudflare | Yes, TLS 443 to ngrok | Yes, via tailnet relay |
| Public URL exists | **No** — reachable only through OpenAI org/workspace identity | Yes, hostname on own domain | Yes, stable dev domain | Yes, `*.ts.net` |
| Who else can attempt requests | Only principals in the associated OpenAI org/workspace | Anyone on the internet reaches the Access edge; rejected before origin | Anyone reaches the ngrok edge; filtered by policy | Anyone reaches the origin's TLS listener |
| Needs own domain | No | Yes, a domain on Cloudflare | No | No |
| Extra vendor in data path | None (OpenAI already sees the traffic) | Cloudflare (terminates TLS, sees plaintext) | ngrok (terminates TLS, sees plaintext) | Tailscale relay (cannot decrypt) |
| Auth ChatGPT can satisfy at the edge | Tunnel is the gate; connector auth may be "No authentication" or OAuth | Managed OAuth (documented by Cloudflare, not tested with ChatGPT) | None by itself: secret path, OpenAI IP category, or origin-implemented OAuth | None: origin must implement OAuth |
| What the origin must do | Bind to loopback or be a stdio child; optionally OAuth | Validate `Cf-Access-Jwt-Assertion` (sig, `iss`, `aud`, `exp`, `nbf`) | Implement OAuth, or accept a shared-secret URL | Implement OAuth and all request authentication |
| Per-request time limit | **120 s absolute**, not reset by progress | 125 s proxy read timeout (Enterprise-only change) | None documented | None documented |
| Other limits | 10 MiB per message, 600 req/min | Quick tunnels unusable (no SSE) | 20,000 requests and 1 GB per month | Beta; undisclosed bandwidth cap; ports 443/8443/10000 |
| Root needed | Not for running the binary per docs (static binary, outbound only); Linux doc shows a system unit only | Service install "typically requires elevated privileges"; foreground token run documented | Service install "requires administrator privileges" in most cases; foreground run does not | `tailscaled` "runs as root"; unprivileged Funnel unverified |
| Cost | No price stated; needs a Platform org and API key | Free plan (payment method requested) | Free | Free ("all plans") |
| ChatGPT plan dependency | Same as any custom MCP server — see open question | Same | Same | Same |
| Maturity | v0.0.22, 22 releases in under a year | GA | GA | Beta |

Reading of the matrix for this design:

1. **First choice: OpenAI Secure MCP Tunnel**, if the operator's ChatGPT account is allowed to add a custom MCP server with write tools. It is the only option with no public hostname at all, no domain, and no additional vendor. Costs: a 120-second hard deadline, a v0.0.x client, and dependence on an OpenAI Platform organization and API key.
2. **Fallback: Cloudflare named tunnel + self-hosted Access application with Managed OAuth**, since a domain on Cloudflare is already a prerequisite the operator can meet. The origin validates the Access JWT. Costs: a public hostname exists, Cloudflare sees plaintext, 125-second read timeout, and the ChatGPT ↔ Managed OAuth handshake is untested.
3. **ngrok** is the quickest to try but gives ChatGPT no real identity check at the edge on its own (secret path + OpenAI IP category is a shared secret plus a network filter), and the free quota is 20,000 requests a month.
4. **Tailscale Funnel** is the weakest fit: no edge authentication, beta, undisclosed bandwidth limits, and the daemon is documented as running as root.

---

## Open questions / could not verify

1. **Which ChatGPT plans can add a custom MCP server with write tools in December 2026?** Help center: Business and Enterprise/Edu have full MCP; Pro has read/fetch; Plus/Go/Free not mentioned. Community posts conflict. Must be checked on the operator's own account at `chatgpt.com/plugins` (is "Add custom MCP server" present, is "Tunnel" offered under Connection, are write tools callable).
2. **Does a personal ChatGPT account see a tunnel created in its personal Platform organization?** The guide says to "use the personal Platform organization that belongs to that account" but gives no walkthrough for personal plans.
3. **Is there a charge for Secure MCP Tunnel, or a requirement for API billing to be enabled?** No page states a price.
4. **Does `tunnel-client` run under a `systemd --user` unit on Linux?** Only a system-level unit is documented. The binary was downloaded and checksum-verified but not executed in this session.
5. **Does the 120-second deadline apply per JSON-RPC request only, so that a sequence of short polling tool calls is unaffected?** The wording ("Request deadline", "from when the request enters the hosted queue through final response delivery") implies per request; not tested.
6. **ChatGPT's own tool-call timeout** for custom MCP servers (independent of any tunnel) is not stated on the pages fetched.
7. **ChatGPT ↔ Cloudflare Access Managed OAuth end to end**: undocumented by both vendors. Unknown: whether Access metadata advertises PKCE `S256` and `iss`, which ChatGPT redirect URI must be allowlisted, whether ChatGPT's connector setup accepts Access's DCR.
8. **Cloudflare's 125-second Proxy Read Timeout and SSE**: the docs define it as the origin not providing "an HTTP response" in time; they do not say whether periodic SSE bytes keep a stream alive beyond 125 seconds.
9. **Zero Trust Free plan user limit**: the pricing page fetched did not show the number; only that the free plan exists and asks for payment details.
10. **Unprivileged Tailscale with Funnel** (userspace networking, non-root `tailscaled`): not stated in the docs.
11. **ngrok per-request or idle-stream timeouts**: none found.

---

## Implications for the bridge design

1. **No tool call may wait for a Claude Code turn to finish.** Design every long operation as start → poll: `start_turn` returns a job id within seconds; `get_turn_status` / `get_turn_result` return within seconds each. Budget each call well under 120 s (Secure MCP Tunnel) and 125 s (Cloudflare). Do not rely on progress notifications to extend a call.
2. **Keep single responses far below 10 MiB**; page or truncate Claude Code output and offer a "fetch more" tool.
3. **Make the transport pluggable behind one localhost Streamable HTTP listener.** Both `tunnel-client` (`--mcp-server-url http://127.0.0.1:<port>/mcp`) and `cloudflared` forward to the same origin, so switching option 1 ↔ option 2 is a deployment change, not a code change. If plaintext HTTP on loopback is used with OAuth discovery through the tunnel, note the client flag `--harpoon.allow-plaintext-http`.
4. **Authentication layers by option.**
   - Secure MCP Tunnel: the tunnel association is the access gate. Create a *restricted* runtime key (Tunnels Read + Use), store it mode 0600, never an admin key. Decide explicitly whether the connector is "No authentication" (trust = OpenAI workspace membership) or OAuth.
   - Cloudflare: implement an Access-JWT verifier in the origin (JWKS from `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`, select by `kid`, check `iss`, `aud`, `exp`, `nbf`, and pin the single allowed email). Do not emit your own `WWW-Authenticate`. Create the Access application *before* the tunnel route.
   - Never design around a static bearer token or API key from ChatGPT: it cannot send one.
5. **Loopback is not an authentication boundary on a shared machine.** Any local process can call the listener and bypass the tunnel. Either require the Access JWT on every request (Cloudflare path), or bind to a Unix socket / per-start random secret that only the tunnel process knows (OpenAI path; `tunnel-client` can also spawn the server over stdio, which removes the listener entirely).
6. **Run both daemons as the unprivileged user** with user-level supervision, and treat that as something to prove in a spike (open question 4), since vendors document only system-level services on Linux.
7. **Health gating.** ChatGPT discovery and every call fail while `tunnel-client` is not polling ("If the client is not connected, requests through the tunnel fail until `tunnel-client` reconnects"). Expose/consume `/readyz` in the bridge's own health check and surface "tunnel down" distinctly from "Claude Code failed".
8. **First spike, before any code:** on the operator's ChatGPT account, confirm that "Add custom MCP server" → Connection: Tunnel exists and that a write tool can be invoked, using the client's embedded demo server. If not available on that plan, go straight to the Cloudflare path and spike the Managed OAuth handshake with ChatGPT instead.
