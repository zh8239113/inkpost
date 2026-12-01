# Inkpost — Stage 1 Spec (126 + QQ, local)

Inkpost is a general-purpose email MCP server. Stage 1 delivers IMAP/SMTP support for NetEase (126/163) and QQ mail, running locally.

## Tech
- Python 3.11+, official MCP Python SDK (`mcp`, FastMCP).
- Transports: stdio and Streamable HTTP (path `/mcp`). CLI: `inkpost serve --transport stdio|http --host 127.0.0.1 --port 8800 --config path`.
- Packaging: `pyproject.toml` (src layout `src/inkpost`), console script `inkpost`. Dev deps: pytest, ruff.

## Config
- `config.example.toml` committed; real `config.toml` is git-ignored.
- Credentials NEVER in the repo or config file: read from env var (e.g. `password_env = "INKPOST_126_PASSWORD"`) or a secrets file (`password_file = "~/.config/inkpost/secrets/126.txt"`). Never log or return credentials in tool output or errors.
- Multiple accounts. Each account: `id`, `provider` preset (`126`, `163`, `qq`, `custom`), `address`, optional server overrides, `mode` = `readonly` | `draft` | `full`.
- Global `[features] send_email = false` (default off). When off, `send_email` tool is NOT registered at all. Even when on, only accounts with mode `full` may send.

## Presets
- 126: imap.126.com:993 SSL / smtp.126.com:465 SSL
- 163: imap.163.com:993 / smtp.163.com:465
- QQ: imap.qq.com:993 / smtp.qq.com:465
- NetEase (126/163): after LOGIN must send IMAP `ID` command (name/version/vendor/support-email), otherwise SELECT fails with "Unsafe Login".
- NetEase server-side keyword SEARCH (FROM/SUBJECT/TEXT) is unreliable → send date/unseen criteria to server, do sender/subject matching locally on fetched headers (decoded). Preset flag e.g. `local_keyword_search = true`.
- Trash/Drafts/Sent folders detected via SPECIAL-USE (\Trash, \Drafts, \Sent, \Junk) or name probing incl. Chinese names (已删除, 草稿箱, 已发送, 垃圾邮件 ...) with modified UTF-7 decode/encode. Config may override folder names.

## Tools
- `list_accounts` — id, address, provider, mode (no secrets).
- `list_folders(account)` — decoded names + special-use role.
- `search_messages(account, folder="INBOX", sender?, subject?, since?, before?, unread_only?, limit=20 (max 100), offset/cursor)` — returns uid, from, subject, date, flags, has_attachments. Paginated, hard cap.
- `read_message(account, folder, uid, max_chars?)` — uses BODY.PEEK (does NOT set \Seen). Body converted to plain text (HTML→text). Attachments only listed (index, filename, size, content-type).
- `download_attachment(account, folder, uid, index, dest_dir)` — saves into configured/allowed dir only, sanitized filename, never overwrites (add suffix), no path traversal.
- `mark_read` / `mark_unread(account, folder, uids)`; `flag(account, folder, uids, flagged=true)`. See Permissions.
- `move_to_trash(account, folder, uids)` — UID MOVE if supported; else UID COPY to trash + UID STORE \Deleted + UID EXPUNGE restricted to those UIDs (requires UIDPLUS; if no UIDPLUS, refuse rather than plain EXPUNGE).
- `save_draft(account, to, subject, body, cc?, bcc?, in_reply_to?)` — APPEND to Drafts with \Draft flag.
- `send_email(...)` — implemented, gated by feature flag (see Config).
- NO permanent delete tool. Never EXPUNGE anything beyond the targeted UIDs.

## Permissions
- `readonly`: list/search/read/download only.
- `draft`: readonly + mark_read/unread, flag, move_to_trash, save_draft.
- `full`: draft + send_email (if feature enabled).

## Safety / correctness
- Always use UID commands (never sequence numbers). Validate UIDs are positive ints; validate folder names; quote/encode properly; reject CR/LF in header inputs (header injection).
- Decode RFC2047 headers, charsets (gbk/gb18030/gb2312 fallbacks), modified UTF-7 folder names.
- Tool outputs treat email content as untrusted data (mark it clearly as external content).
- Errors returned without credentials.
- Auth abstraction: `Authenticator` interface with `PasswordAuth` now and an `OAuth2` (XOAUTH2) extension point for Stage 2 (Outlook) — not implemented.

## Tests
- pytest, no real mailbox. Use mocks/fake IMAP server. Cover: ID command for NetEase, PEEK, UID handling, fallback move path, mUTF-7, folder detection, permissions, send_email gating, attachment path safety, header injection rejection.

## Docs
- README bilingual (中文/English): install, config, how to enable IMAP/SMTP + 授权码 in 126 and QQ, Grok Bot/MCP client hookup (stdio/http).

## Out of scope (Stage 1)
- Outlook/OAuth implementation (Stage 2), Docker/deploy (Stage 3).

## Console (账号控制台) — approved 2026-11-30

Goal: let users hand IMAP/SMTP authorization codes (授权码) to the Docker service conveniently and have them stored and used safely.

### Ports / exposure
- Console and MCP run on two separate ports. Console default `8080`, MCP (Streamable HTTP `/mcp`) default `8000`.
- Console is LAN-only by default (bind to a LAN/private address or 0.0.0.0 inside Docker; refuse/reject requests from non-private source IPs by default). Plain `http://IP:port` is fine. Mapping the console to the public internet is the user's own choice and responsibility (document the risk).
- MCP port is expected to be exposed publicly (so Grok Bot can reach it) and therefore MUST require auth.

### Login
- Admin password login. Set on first launch (setup page) or given via env var (e.g. `INKPOST_ADMIN_PASSWORD` / `INKPOST_ADMIN_PASSWORD_FILE`). Store only a strong hash (scrypt/argon2/pbkdf2). Session cookie HttpOnly + SameSite; CSRF protection on all POST forms; login rate limiting.

### Accounts
- Choose mailbox type from presets (126/163/QQ/… and custom). Each preset shows step-by-step instructions for generating the authorization code plus a direct link to the provider's settings page.
- Enter address + authorization code → test IMAP and SMTP connectivity; save only if the test passes.
- Edit and delete accounts; set permission mode (`readonly` / `draft` / `full`).
- Account status: when an account's credentials stop working (login failure on use or re-test), mark it red on the page.
- Outlook: "登录微软 / Sign in with Microsoft" button is a placeholder only (Stage 2).

### Secret storage
- Authorization codes are stored encrypted in the data volume `/data` (configurable data dir). Use authenticated encryption (e.g. AES-GCM / Fernet).
- Master key from env var or Docker secret (e.g. `INKPOST_MASTER_KEY` / `INKPOST_MASTER_KEY_FILE`, `/run/secrets/...`); if absent, auto-generate on first start and save into `/data` with mode 600.
- Secrets never appear in logs, page HTML (edit forms must not echo the code back), error messages or MCP tool output.
- Keep the existing env-var / password_file config path and add CLI `inkpost account add` (prompts for the code without echo; can run the connectivity test).

### MCP auth
- MCP HTTP requires a bearer credential. Manual tokens are generated and revoked in the console (show the full token once at creation; store only a hash). Requests without a valid token → 401. When `public_url` is set, the same port is also an OAuth 2.1 authorization server (see OAuth); manual tokens keep working.
- stdio transport unchanged (local, no token).
- This closes the Stage 1 review leftover "HTTP mode has no auth". Also fix the leftover "move_to_trash on the trash folder itself is not refused" (refuse it).

### Packaging
- Provide `Dockerfile` and `docker-compose.example.yml` as examples (volume `/data`, ports 8080/8000, secrets). Do not deploy; do not run docker during development.

### Frontend
- Keep it simple: server-side rendered HTML templates with a little JS. No heavy frontend framework or build step.

### Tests
- No real mailbox. Cover: admin setup/login/CSRF, LAN-only enforcement, test-before-save with fake IMAP/SMTP, encryption round-trip and master-key generation (file mode 600), secrets not rendered in HTML/logs, Bearer token create/verify/revoke and 401 on MCP, red status on failure, trash-self-move refused, `inkpost account add`.

## OAuth — MCP authorization server

MCP HTTP speaks OAuth 2.1 when a public base URL is configured. Manual Bearer tokens stay valid as a fallback. stdio is unchanged and does not use OAuth.

### When it is on
- `public_url` comes from `[server] public_url` in `config.toml` or from `INKPOST_PUBLIC_URL` (the environment wins). Example: `https://mail.example.com`. It is the issuer and the origin of the MCP resource. The resource URL is `{public_url}/mcp`. The issuer string has no trailing slash, and both discovery documents use that same string.
- Behind a reverse proxy this value is required. Proxy only the MCP port, including `/.well-known/*`, `/authorize`, `/token`, `/register`, `/revoke`, and `/oauth/consent`. Do not reverse-proxy the console.
- Forwarded headers are ignored unless `[server] trusted_proxies` or `INKPOST_TRUSTED_PROXIES` lists the proxy IPs. The default is empty, so `X-Forwarded-For` is not a client address.
- When `public_url` is set, Host and Origin checks stay on. The public host, the bind address, and loopback are allowed, so a same-machine proxy that preserves `Host: mail.example.com` can reach `/mcp`.
- If `public_url` is missing or not a usable issuer, OAuth routes are not mounted. HTTP still requires a manual Bearer token. The process logs how to set the URL.

### Discovery (public, no auth, on the MCP port)
- Protected Resource Metadata (RFC 9728) at `/.well-known/oauth-protected-resource` and `/.well-known/oauth-protected-resource/mcp`. Both documents are identical. `resource` is `{public_url}/mcp`. `authorization_servers[0]` equals the authorization server `issuer` (no trailing slash). `scopes_supported` includes `mail`.
- Authorization Server Metadata (RFC 8414) at `/.well-known/oauth-authorization-server`, including `registration_endpoint`, `code_challenge_methods_supported: ["S256"]`, `token_endpoint_auth_methods_supported: ["none"]`, grant types `authorization_code` and `refresh_token`, and `scopes_supported` (at least `mail`).
- A 401 from `/mcp` includes `WWW-Authenticate: Bearer ... resource_metadata="{public_url}/.well-known/oauth-protected-resource"`.

### Registration and grants
- Dynamic client registration (RFC 7591) accepts only public clients: `token_endpoint_auth_method` must be `"none"`. `application_type` may be omitted. Confidential clients are rejected, so no client secret is stored.
- A registration body is limited to 8 KB. `client_name` is at most 64 characters. `redirect_uris` is at most 10 entries, each at most 512 characters. `logo_uri`, `jwks`, and `jwks_uri` are accepted but dropped: they are not stored in `oauth.json`, not echoed in the registration response, and not shown on the consent page or console. Grok Bot sends `logo_uri` and five redirect URIs (the metadata at `https://cursor.com/oauth/mcp-client.json`), and that registration must succeed. Unknown metadata fields are ignored. At most 50 clients are stored.
- A rejected registration (400 or 413) is logged with the peer IP, status, `error`, and `error_description` only. The request body is never logged. A client that never completes authorization is removed after 24 hours.
- `/register` and `/authorize` are rate-limited per IP and globally.
- A registration is accepted or rejected as a whole. `cursor://` redirect URIs are allowed, so a registration that also contains `https://www.cursor.com/agents/mcp/oauth/callback` and `http://localhost:8787/callback` succeeds.
- Redirect rules: `https` only for non-loopback hosts; `http` only for loopback (`localhost`, `127.0.0.1`, `::1`); other custom schemes match `^[a-z][a-z0-9+.-]*$` except dangerous ones (`javascript`, `data`, `file`, `intent`, `view-source`, `ftp`, `ws`, `wss`, and similar). Fragments and userinfo are rejected. At authorization time `redirect_uri` must exactly match a registered URI.
- Errors from `/authorize` before consent (unknown client, redirect mismatch, bad scope, bad resource) are a local error page. They are not redirects, so the endpoint is not an open redirect.
- Authorization code plus PKCE S256 only. Codes expire within 10 minutes and are single-use. Presenting a code that was already exchanged revokes the access and refresh tokens that exchange issued.
- Refresh tokens rotate. The presented refresh token is invalidated when a new one is issued. Presenting a refresh token that was already rotated revokes that whole token family (access and refresh).
- `resource` (RFC 8707) binds the token audience to `{public_url}/mcp`. A different resource is rejected. Tokens are not valid for any other resource.
- `POST /revoke` accepts a public client with `token` and `client_id` and no client secret. It revokes only that token's family. An unknown token still returns 200.

### Consent
- The consent page is served on the MCP port, in Chinese. It shows the client name and `redirect_uri` (escaped), asks for the same admin password as the console, then offers agree or deny.
- Agree and deny respond with HTTP 200 and a page that links, and meta-refreshes, to the registered `redirect_uri`. The response CSP `form-action` includes that redirect's origin (or custom scheme, such as `cursor:`), `frame-ancestors 'none'`, and `X-Frame-Options: DENY`. The browser is not sent a cross-origin 302 from the form post.
- The form has a CSRF token. Failed passwords use their own counter, separate from console logins, plus a global budget of 20 failures per 10 minutes. Exhausting either one rejects the consent page and does not lock the console. Password hashing runs off the event loop; if both scrypt slots are busy the consent page returns 503 instead of waiting.
- An admin password supplied by `INKPOST_ADMIN_PASSWORD` or `INKPOST_ADMIN_PASSWORD_FILE` must be 8 to 256 characters, the same lower bound as the console form.

### Storage and lifetimes
- Authorization codes, access tokens, and refresh tokens are stored only as hashes in the data directory. File writes run off the event loop. Expired pending requests, codes, access tokens, and refresh families are removed on write. A used refresh token is kept until that family has fully expired, so a replay can still be detected.
- Each client has at most 5 pending consent requests; a newer one drops the oldest.
- `last_used` for a client is written at most once every 5 minutes.
- Access tokens expire after 1 hour. Refresh tokens expire after 30 days.
- The console lists authorized clients (name, registration time, last-used time) and can revoke one after a confirmation page with CSRF. Revocation invalidates that client's access and refresh tokens immediately.

### Manual tokens
- Console-issued Bearer tokens continue to work on the MCP endpoint alongside OAuth access tokens.
