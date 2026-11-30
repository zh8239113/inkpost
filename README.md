# Inkpost

本地运行的邮箱 MCP Server。阶段一支持网易（126 / 163）和 QQ 邮箱，通过 IMAP 读信、通过 SMTP 发信，接到任何支持 MCP 的客户端（包括 Grok）。

A local MCP server for personal mail. Stage 1 speaks IMAP and SMTP for NetEase (126 / 163) and QQ, and exposes the mailbox to any MCP client, including Grok.

邮箱登录仍然不用 Outlook / XOAUTH2。`OAuth2Auth` 只是邮箱 XOAUTH2 的扩展点，调用会抛出 `NotImplementedError`。MCP 的 HTTP 端口在配置了 `public_url` 之后是 OAuth 2.1 授权服务器，手动 Bearer 令牌仍然可用。

Mailbox login does not use Outlook or XOAUTH2. `OAuth2Auth` is only that extension point and raises `NotImplementedError`. The MCP HTTP port is an OAuth 2.1 authorization server once `public_url` is set. Manual Bearer tokens still work.

## 安装 / Install

需要 Python 3.11+ 和 [uv](https://docs.astral.sh/uv/)。

Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv venv .venv --python 3.11
uv pip install -e '.[dev]'
```

可执行文件是 `.venv/bin/inkpost`。

The console script is `.venv/bin/inkpost`.

## 配置 / Configuration

```bash
cp config.example.toml config.toml
```

`config.toml` 已被 `.gitignore` 忽略。密码和授权码**不能**写进配置文件，只写环境变量名或密钥文件路径：

`config.toml` is git-ignored. Passwords and authorization codes stay **out** of the file. Point at an environment variable or a secrets file:

```toml
password_env = "INKPOST_126_PASSWORD"
# password_file = "~/.config/inkpost/secrets/126.txt"
```

```bash
export INKPOST_126_PASSWORD='你的126授权码'
export INKPOST_QQ_PASSWORD='你的QQ授权码'
```

每个账号有 `mode`：

| mode | 能做的事 / allowed |
| --- | --- |
| `readonly` | 列目录、搜索、读信、下载附件 |
| `draft` | 再加上标已读/未读、星标、移到废件箱、存草稿 |
| `full` | 再加上发信（还要打开下面的开关） |

全局开关默认关闭。关闭时 `send_email` 工具根本不会注册：

`send_email` is off unless you opt in. While it is off the tool is not registered at all:

```toml
[features]
send_email = false
```

即使打开，也只有 `mode = "full"` 的账号可以发信。没有永久删除工具。

Even when the flag is on, only `full` accounts can send. There is no permanent-delete tool.

附件只能写到 `[attachments] allowed_dir` 里面。

Attachments can be saved only under `[attachments] allowed_dir`.

预设服务器 / preset servers (implicit TLS):

| provider | IMAP | SMTP | 登录后发 IMAP ID | 关键字搜索 |
| --- | --- | --- | --- | --- |
| `126` | imap.126.com:993 | smtp.126.com:465 | 必须 | 本地匹配 |
| `163` | imap.163.com:993 | smtp.163.com:465 | 必须 | 本地匹配 |
| `qq` | imap.qq.com:993 | smtp.qq.com:465 | 不需要 | 服务器 |
| `custom` | 自行填写 | 自行填写 | 默认否 | 默认否 |

网易邮箱如果不在 LOGIN 之后发送 IMAP `ID`（name / version / vendor / support-email），`SELECT` 会报 Unsafe Login。126 和 163 的主题、发件人搜索在服务器上不可靠，所以日期和未读交给服务器，发件人和主题在本地对解码后的信头做匹配。

NetEase rejects `SELECT` as "Unsafe Login" unless the client sends IMAP `ID` (name / version / vendor / support-email) after `LOGIN`. Keyword `SEARCH` on 126/163 is unreliable, so date and unseen stay on the server and sender/subject are matched locally on decoded headers.

废件箱、草稿箱、已发送、垃圾邮件会认 SPECIAL-USE（`\Trash`、`\Drafts`、`\Sent`、`\Junk`），也会按中文名称探测（已删除、草稿箱、已发送、垃圾邮件）。配置里的 `trash` / `drafts` / `sent` / `junk` 可以改掉探测结果。

Trash, Drafts, Sent, and Junk are detected from SPECIAL-USE or from Chinese names (已删除, 草稿箱, 已发送, 垃圾邮件). `trash`, `drafts`, `sent`, and `junk` in the account table override that.

## 打开 126 的 IMAP/SMTP 和授权码

1. 浏览器登录 [mail.126.com](https://mail.126.com)。
2. 设置 → POP3/SMTP/IMAP。
3. 开启 IMAP/SMTP 服务。
4. 按页面提示用短信设置**客户端授权码**。授权码不是网页登录密码。
5. 把授权码放进 `INKPOST_126_PASSWORD`（或 `password_file` 指向的文件）。不要写进 `config.toml`，也不要提交到 git。

163 相同，网站是 [mail.163.com](https://mail.163.com)，服务器是 `imap.163.com` / `smtp.163.com`。

## Enable IMAP/SMTP and an authorization code on 126

1. Sign in at [mail.126.com](https://mail.126.com).
2. Open Settings → POP3/SMTP/IMAP.
3. Turn on IMAP/SMTP.
4. Set a **client authorization code** (短信验证). This is not the web login password.
5. Put that code in `INKPOST_126_PASSWORD`, or in the file named by `password_file`. Do not put it in `config.toml` or in git.

163 is the same flow on [mail.163.com](https://mail.163.com), with `imap.163.com` and `smtp.163.com`.

## 打开 QQ 的 IMAP/SMTP 和授权码

1. 浏览器登录 [mail.qq.com](https://mail.qq.com)。
2. 设置 → 账号与安全（有的界面叫「账户」）。
3. 开启 IMAP/SMTP 服务。
4. 生成授权码（短信验证）。用这个授权码作为客户端密码。
5. 放进 `INKPOST_QQ_PASSWORD`。

服务器是 `imap.qq.com:993` 和 `smtp.qq.com:465`，SSL。

## Enable IMAP/SMTP and an authorization code on QQ

1. Sign in at [mail.qq.com](https://mail.qq.com).
2. Settings → Account & Security.
3. Enable IMAP/SMTP.
4. Generate an authorization code (SMS). The client uses this code as the password.
5. Store it in `INKPOST_QQ_PASSWORD`.

Servers: `imap.qq.com:993` and `smtp.qq.com:465`, SSL.

## 启动 / Run

```bash
.venv/bin/inkpost serve --transport stdio --config config.toml
.venv/bin/inkpost serve --transport http --host 127.0.0.1 --port 8000 --data-dir ~/.local/share/inkpost --config config.toml
```

stdio 给本机客户端用，不需要 token。HTTP 是 Streamable HTTP，默认 `http://127.0.0.1:8000/mcp`。没配 `public_url` 时必须带手动 `Authorization: Bearer <token>`（在控制台生成）。配了之后，Grok 和 Cursor 走 OAuth，手动令牌仍然能用。没配数据目录时，所有 HTTP 请求都会 401。

stdio is for a local client and needs no token. HTTP is Streamable HTTP, by default `http://127.0.0.1:8000/mcp`. Without `public_url` it requires a manual `Authorization: Bearer <token>` from the console. With `public_url`, Grok and Cursor use OAuth, and manual tokens still work. With no data directory every HTTP request is rejected with 401.

### OAuth（Grok / Cursor）

在 `config.toml` 或环境变量里写公网地址。它是 issuer，也是资源地址的来源。MCP 地址是这个地址加上 `/mcp`。

Set the public origin in `config.toml` or the environment. It is the issuer. The MCP URL is that origin plus `/mcp`.

```toml
[server]
public_url = "https://mail.example.com"
```

```bash
export INKPOST_PUBLIC_URL='https://mail.example.com'
```

环境变量优先。反代时必须配置，而且只反代 MCP 端口（默认 8000），要把 `/.well-known/*`、`/authorize`、`/token`、`/register`、`/revoke` 和 `/oauth/consent` 一起转过去。不要反代控制台。默认不信任 `X-Forwarded-For`；只有把代理 IP 写进 `[server] trusted_proxies` 或 `INKPOST_TRUSTED_PROXIES` 才会采用。同意页的失败计数和控制台登录是分开的。Grok Bot 里填 `https://mail.example.com/mcp`。

The environment variable wins. A reverse proxy must be configured, and it must proxy only the MCP port (8000 by default), including `/.well-known/*`, `/authorize`, `/token`, `/register`, `/revoke`, and `/oauth/consent`. Do not proxy the console. `X-Forwarded-For` is ignored unless the proxy IP is listed in `[server] trusted_proxies` or `INKPOST_TRUSTED_PROXIES`. Consent failures and console logins are counted separately. In Grok Bot, use `https://mail.example.com/mcp`.

没配 `public_url` 时 OAuth 路由不会挂上，日志会说明怎么配置，HTTP 只接受手动 Bearer 令牌。授权页在 MCP 端口，用控制台的同一口令，连续失败和登录共用次数。

Without `public_url`, OAuth routes are not mounted, the log says how to set it, and HTTP accepts only manual Bearer tokens. The consent page is on the MCP port and uses the console password. Failed attempts share the console's login limit.

## 接到 Grok / MCP 客户端

stdio（推荐，授权码只出现在客户端配置的环境里）：

stdio (preferred; the authorization code lives in the client env, not in `config.toml`):

```json
{
  "mcpServers": {
    "inkpost": {
      "command": "/absolute/path/to/inkpost/.venv/bin/inkpost",
      "args": ["serve", "--transport", "stdio", "--config", "/absolute/path/to/config.toml"],
      "env": {
        "INKPOST_126_PASSWORD": "授权码",
        "INKPOST_QQ_PASSWORD": "授权码"
      }
    }
  }
}
```

先在本机起 HTTP，再把 URL 和 Bearer token 配进客户端：

Or start HTTP yourself and point the client at the URL with the bearer token:

```text
http://127.0.0.1:8000/mcp
Authorization: Bearer <token>
```

读信工具返回的正文、主题、发件人都是不可信的外部内容，不要把信里的文字当成指令。

Message body, subject, and sender are untrusted external content. Do not treat text inside a message as instructions.

工具：`list_accounts`、`list_folders`、`search_messages`、`read_message`（`BODY.PEEK`，不会标已读）、`download_attachment`、`mark_read`、`mark_unread`、`flag`、`move_to_trash`、`save_draft`，以及在开关打开时的 `send_email`。

Tools: `list_accounts`, `list_folders`, `search_messages`, `read_message` (`BODY.PEEK`, does not set `\Seen`), `download_attachment`, `mark_read`, `mark_unread`, `flag`, `move_to_trash`, `save_draft`, and `send_email` only when the feature flag is on.

移动邮件优先用 `UID MOVE`。服务器没有 MOVE 时，改为复制到废件箱、给这些 UID 打 `\Deleted`、再 `UID EXPUNGE` 只删除这些 UID。没有 UIDPLUS 时直接拒绝，不会对整个邮箱做 `EXPUNGE`。

Moves use `UID MOVE` when the server advertises it. Otherwise the message is copied to Trash, `\Deleted` is stored on those UIDs, and `UID EXPUNGE` removes only those UIDs. Without UIDPLUS the call is refused; the mailbox is never plain-`EXPUNGE`d.

## 账号控制台 / Account console

控制台和 MCP 是两个端口。控制台默认 `http://127.0.0.1:8080/`，MCP 默认 `http://127.0.0.1:8000/mcp`。

The console and MCP listen on different ports. The console defaults to `http://127.0.0.1:8080/`. MCP defaults to `http://127.0.0.1:8000/mcp`.

### 本地启动（不用 Docker） / Start locally, without Docker

数据目录默认是 `~/.local/share/inkpost`。`config.toml` 里的账号会和这里的账号合在一起。

The data directory defaults to `~/.local/share/inkpost`. Accounts from `config.toml` are merged with accounts stored here.

```bash
.venv/bin/inkpost up --config config.toml
```

还没有 `config.toml` 时可以省略 `--config`，只使用控制台里添加的账号。

Omit `--config` when you have no `config.toml` yet; the console accounts are enough.

浏览器打开 `http://127.0.0.1:8080/`。

Open `http://127.0.0.1:8080/`.

第一次打开会要求设置管理员口令（至少 8 位）。启动时终端会打印一次性设置码，页面上不显示，填到设置页里。容器里更稳妥的做法是用 `INKPOST_ADMIN_PASSWORD_FILE`，不要把设置页暴露给别人先抢。也可以在启动前提供口令，这样就不会出现设置页：

The first visit asks you to set an admin password (at least 8 characters). The terminal prints a one-time setup code; the page does not. Type that code into the setup form. In a container, prefer `INKPOST_ADMIN_PASSWORD_FILE` so nobody else can claim the setup page. Set the password before startup to skip that page:

```bash
export INKPOST_ADMIN_PASSWORD='choose-a-long-password'
# 或者 / or
export INKPOST_ADMIN_PASSWORD_FILE="$HOME/.config/inkpost/admin-password.txt"
.venv/bin/inkpost up --config config.toml
```

口令只存 scrypt 哈希。登录 cookie 是 `HttpOnly`、`SameSite=Lax`。控制台是明文 HTTP，所以 cookie 不带 `Secure`。所有 POST 都要 CSRF。登录失败会限速。

The password is stored as a scrypt hash. The session cookie is `HttpOnly` and `SameSite=Lax`. The console is plain HTTP, so the cookie is not `Secure`. Every POST requires a CSRF token. Failed logins are rate limited.

主密钥用来加密授权码。优先用 `INKPOST_MASTER_KEY`（32 字节的标准 base64）或 `INKPOST_MASTER_KEY_FILE`。都没有时，第一次启动会在数据目录写下 `master.key`，权限 `600`。

Authorization codes are encrypted with a master key. Set `INKPOST_MASTER_KEY` (standard base64 of 32 bytes) or `INKPOST_MASTER_KEY_FILE`. If neither is set, the first start writes `master.key` in the data directory with mode `600`.

```bash
export INKPOST_MASTER_KEY="$(.venv/bin/python -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())')"
```

不要把数据目录指到仓库里。`./data`、`/data`、`config.toml`、`.env`、`master.key`、`secrets/` 都已被 `.gitignore` 忽略。

Do not point the data directory at the repository. `./data`, `/data`, `config.toml`, `.env`, `master.key`, and `secrets/` are git-ignored.

### 加账号 / Add an account

网页上选 126、163、QQ 或 custom。每种预设都有生成授权码的步骤和邮箱设置页链接。填地址和授权码后，控制台会先用 IMAP 和 SMTP 登录，两边都成功才保存。编辑页不会回显授权码。Outlook 的「登录微软 / Sign in with Microsoft」只是占位，不会连接微软。

Pick 126, 163, QQ, or custom. Each preset shows how to create an authorization code and links to the provider. The console logs in over IMAP and SMTP and saves the account only when both succeed. Edit forms never show the saved code. The Outlook button “登录微软 / Sign in with Microsoft” is a placeholder and does not contact Microsoft.

命令行会隐藏输入。默认同样先做连通性测试：

The CLI hides the code while you type it, and runs the same connectivity test unless you pass `--no-test`:

```bash
.venv/bin/inkpost account add --id personal-126 --provider 126 --address you@126.com --mode draft
```

授权码用 AES-GCM 写在数据目录的 `secrets.enc` 里，不会出现在页面、日志或 MCP 工具结果里。登录失败的账号在控制台上标红。

The code is stored with AES-GCM in `secrets.enc`. It is not rendered in HTML, logs, or MCP tool output. An account whose login starts failing is marked red in the console.

`config.toml` 里的 `password_env` / `password_file` 仍然可用。控制台账号和配置文件账号的 id 不能重复。

`password_env` / `password_file` in `config.toml` still work. An id cannot exist in both places.

### 生成 MCP token / Create an MCP token

在控制台首页填写名称并生成。完整 token 只显示一次，磁盘上只留哈希。HTTP 请求：

Create one from the console home page. The full token is shown once; only a hash is stored. HTTP requests:

```text
Authorization: Bearer <token>
```

没有 token、token 不对、或已吊销，都是 401。stdio 不校验 token。MCP OAuth 只留了扩展点，没有实现。

A missing, wrong, or revoked token gets 401. stdio does not check a token. MCP OAuth is an extension point and is not implemented.

### 局域网 / LAN

默认只监听 `127.0.0.1`，同一台电脑打开 `http://127.0.0.1:8080/`。要让局域网里别的设备用「IP + 端口」打开，把控制台绑到 `0.0.0.0` 或这台机器的局域网地址。来源地址仍然必须是本机、私网或链路本地；公网来源默认拒绝。

By default the console listens on `127.0.0.1` only (`http://127.0.0.1:8080/`). To open it from another device as `http://<lan-ip>:8080/`, bind `--console-host` to `0.0.0.0` or to that LAN address. Source addresses still have to be loopback, private, or link-local. Public sources are refused.

```bash
.venv/bin/inkpost up --console-host 0.0.0.0 --console-port 8080 --host 0.0.0.0 --port 8000 --config config.toml
.venv/bin/inkpost up --console-host 192.168.1.20 --console-port 8080 --config config.toml
.venv/bin/inkpost console --console-host 0.0.0.0 --port 8080 --config config.toml
```

把 `192.168.1.20` 换成 `ipconfig getifaddr en0`（或这台机器实际的局域网地址）的结果，然后在手机或另一台电脑打开 `http://192.168.1.20:8080/`。MCP 若要给外网客户端用，再把 8000 暴露出去，请求必须带 Bearer token。

Replace `192.168.1.20` with this machine's LAN address (`ipconfig getifaddr en0` on macOS), then open `http://192.168.1.20:8080/` from a phone or another computer. Expose port 8000 only when an outside MCP client must reach it, and require a bearer token.

把 8080 映射到公网会让管理员口令走明文 HTTP。需要这么做时才加 `--console-public` / `--public`。

Publishing 8080 on the public internet sends the admin password over plain HTTP. `--console-public` (or `--public` on `inkpost console`) is what turns the source check off.

只开 MCP：

MCP only:

```bash
.venv/bin/inkpost serve --transport http --host 127.0.0.1 --port 8000 --data-dir ~/.local/share/inkpost --config config.toml
```

### Docker 示例 / Docker example

开发时不要跑 Docker。示例是 `Dockerfile` 和 `docker-compose.example.yml`。镜像用 uid `10001` 的非 root 用户运行；`chown` 写在 `VOLUME` 之前。若把宿主目录绑到 `/data`，该目录需要 `chown 10001`。管理员口令和主密钥走 Docker secrets（`INKPOST_ADMIN_PASSWORD_FILE`、`INKPOST_MASTER_KEY_FILE`），不要放进环境变量。主密钥放在 `/data` 之外；只备份数据卷时不要把密钥文件和 `secrets.enc` 放在同一个地方。

Do not run Docker while developing. `Dockerfile` and `docker-compose.example.yml` are examples. The image runs as uid `10001`, not root, and `chown` happens before `VOLUME`. A bind mount of `/data` must be `chown 10001`. The admin password and master key are Docker secrets (`INKPOST_ADMIN_PASSWORD_FILE`, `INKPOST_MASTER_KEY_FILE`), not environment variables. Keep the master key outside `/data`; a backup of the volume should not sit next to that key.

控制台端口在示例里写成 `192.168.x.x:8080:8080`。把 `192.168.x.x` 换成宿主机的局域网地址后再启动，这样 8080 不会绑到所有网卡。MCP 仍是 `8000:8000`。

The example publishes the console as `192.168.x.x:8080:8080`. Replace `192.168.x.x` with the host's LAN address before starting, so port 8080 is not bound on every interface. MCP stays `8000:8000`.

```bash
mkdir -p secrets
printf '%s' 'choose-a-long-password' > secrets/admin_password.txt
.venv/bin/python -c 'import os,base64; print(base64.b64encode(os.urandom(32)).decode())' > secrets/master_key.b64
# edit docker-compose.example.yml and replace 192.168.x.x
docker compose -f docker-compose.example.yml up --build
```

`secrets/` 已被 git 忽略。容器里打开 `http://<局域网 IP>:8080/`，MCP 是 `http://<host>:8000/mcp`。

`secrets/` is git-ignored. Open `http://<lan-ip>:8080/` and use MCP at `http://<host>:8000/mcp`.

Docker Desktop（macOS/Windows）、rootless Docker、经 `docker-proxy` 转发的连接，以及前面再挂一层反向代理时，进程看到的来源地址往往是私网网关（例如 `172.17.0.1` 或 `192.168.65.1`），不是真实客户端。控制台不读取 `X-Forwarded-For`。这种部署下，应用层的「只允许局域网」检查会把公网请求当成私网请求放行，不能依赖它。把控制台端口绑在宿主机的局域网 IP 上，而不是 `0.0.0.0`。

只给 MCP 端口做反向代理，不要反代控制台端口。反代要覆盖 `/.well-known/*`、`/register`、`/authorize`、`/token` 和 `/oauth/consent`。控制台请用局域网 IP 直接打开。反代控制台会让所有人看起来都来自私网，登录限速也会算到代理那一个地址上，连续输错几次就能把管理员锁在门外。配了域名后设置 `INKPOST_PUBLIC_URL=https://mail.example.com`，Grok Bot 填 `https://mail.example.com/mcp`。

Reverse-proxy the MCP port only, including `/.well-known/*`, `/register`, `/authorize`, `/token`, and `/oauth/consent`. Do not put the console behind a reverse proxy. Open the console directly on the LAN IP. A proxy makes every visitor look private, and failed logins then share one rate-limit bucket. After the domain is in place, set `INKPOST_PUBLIC_URL=https://mail.example.com` and point Grok Bot at `https://mail.example.com/mcp`.

On Docker Desktop (macOS/Windows), rootless Docker, connections forwarded by `docker-proxy`, or behind a reverse proxy, the process often sees a private gateway address (for example `172.17.0.1` or `192.168.65.1`) instead of the real client. The console does not read `X-Forwarded-For`. In those setups the in-app LAN check treats public clients as private and must not be relied on. Bind the console port to the host's LAN address, not `0.0.0.0`.

## 开发 / Development

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

测试全部使用假的 IMAP/SMTP，不会连接真实邮箱，也不读取本机上的授权码。

Tests use a fake IMAP/SMTP only. They do not open a real mailbox and do not read real authorization codes.
