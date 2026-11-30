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
