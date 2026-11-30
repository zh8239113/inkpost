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
- MCP HTTP requires `Authorization: Bearer <token>`. Tokens are generated and revoked in the console (show the full token once at creation; store only a hash). Requests without a valid token → 401. Keep an OAuth extension point (not implemented).
- stdio transport unchanged (local, no token).
- This closes the Stage 1 review leftover "HTTP mode has no auth". Also fix the leftover "move_to_trash on the trash folder itself is not refused" (refuse it).

### Packaging
- Provide `Dockerfile` and `docker-compose.example.yml` as examples (volume `/data`, ports 8080/8000, secrets). Do not deploy; do not run docker during development.

### Frontend
- Keep it simple: server-side rendered HTML templates with a little JS. No heavy frontend framework or build step.

### Tests
- No real mailbox. Cover: admin setup/login/CSRF, LAN-only enforcement, test-before-save with fake IMAP/SMTP, encryption round-trip and master-key generation (file mode 600), secrets not rendered in HTML/logs, Bearer token create/verify/revoke and 401 on MCP, red status on failure, trash-self-move refused, `inkpost account add`.
