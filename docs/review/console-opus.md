# Inkpost 账号控制台审查（Opus）

审查范围：`/Volumes/MacSSD/projects/inkpost` 相对 HEAD `430edfc` 的全部未提交改动（新文件 `console.py`、`console_pages.py`、`vault.py`、`passwords.py`、`mcpauth.py`、`probe.py`、`directory.py`、`Dockerfile`、`docker-compose.example.yml`、`.dockerignore`、新测试，以及 `cli.py`、`server.py`、`service.py`、`imap_client.py`、`smtp_client.py`、`.gitignore`、README 等修改），对照 `docs/spec.md` 末尾「Console (账号控制台)」一节。只读审查，未连接真实邮件服务器，未读取任何凭据，未运行 docker。

本地检查：

- `.venv/bin/pytest -q`：94 passed。
- `.venv/bin/ruff check .`：All checks passed。
- 运行环境：CPython 3.11.15，mcp 2.3.x。
- 本地探测：在临时目录用 `inkpost up --data-dir <tmp> --host 127.0.0.1 --port 18731 --console-host 127.0.0.1 --console-port 18732` 起服务（`INKPOST_ADMIN_PASSWORD` 用测试值），探测后已关闭进程并删除临时目录。结果：
  - `/mcp` 不带 token：POST、GET、DELETE 都是 401，`WWW-Authenticate: Bearer error="invalid_token"`，响应体不含 token。
  - 有效 token：`initialize` 200，`list_accounts` 200，输出不含 token。
  - 在同一个 MCP 会话里吊销 token 后，下一次调用立即 401。超长 token（600 字符）是 401。
  - `/.well-known/oauth-*` 和 `/` 都是 404，没有额外的未鉴权路由。
  - 控制台只看 socket 对端地址，`X-Forwarded-For` 完全不读，无法靠伪造 XFF 绕过来源检查。
  - 登录限速有竞态，可以被并发绕过（见 B1）：5 个并发客户端在一个窗口里送进了 7 次错误口令；25 个并发送进了 18 次，上限应该是 5 次。

总体评价：主体设计是对的。授权码用 AES-256-GCM，每次写入用新的 12 字节随机 nonce，带固定 AAD 和版本头；主密钥的优先顺序是 `INKPOST_MASTER_KEY`，然后 `INKPOST_MASTER_KEY_FILE`，最后 `{data_dir}/master.key`，自动生成时用 `O_EXCL` 和 `0600` 创建，读的时候拒绝 group/other 权限；数据目录新建时是 `0700`，所有文件原子写入并设为 `0600`。管理员口令用 scrypt 加随机盐，用常数时间比较。Bearer token 是 256 位随机数，磁盘上只存 SHA-256，比较用 `compare_digest`，每次请求都重新读 `tokens.json`，所以吊销立即生效。登录后会轮换会话 id（防会话固定），cookie 是 `HttpOnly; SameSite=Lax`，所有 POST 都校验和会话绑定的 CSRF token。页面所有动态值都经过 `html.escape(quote=True)`，CSP 是 `default-src 'none'`。编辑页不回显授权码。错误消息全部经过 `scrub`，日志只记账号 id 和来源 IP。MCP HTTP 没有数据目录时用 `DenyAllVerifier`，一律 401；stdio 不变。对垃圾箱自身执行 move_to_trash 会被拒绝，并且在 SELECT 之前就拒绝。`.gitignore` 覆盖了 `/data/`、`data/`、`config.toml`、`.env*`、`master.key`、`*.key`、`secrets/`（已有测试用 `git check-ignore` 验证）；`.dockerignore` 合理，而且 Dockerfile 只 `COPY` 了 `pyproject.toml`、`README.md`、`src`，不会把密钥打进镜像。

阻塞问题有 4 个：登录限速可以被并发绕过；Docker 示例以 root 运行；compose 示例不符合规格里的 secrets 要求，而且「仅限局域网」在 Docker 下可能完全失效；从控制台存入的账号被 MCP 使用这条主路径没有任何测试。

---

## 必须修（阻塞）

### B1. 登录限速是「先检查、后记账」，并发请求可以绕过；同时 scrypt 没有并发上限

- 位置：`src/inkpost/console.py:265-270`（`_login`）、`src/inkpost/console.py:235-242`（`_setup`）、`src/inkpost/console.py:496-503`（`_limited` / `_fail`）、`src/inkpost/console.py:71-72`、`src/inkpost/console.py:145-147`（`ThreadingHTTPServer`）
- 问题：`ThreadingHTTPServer` 每个连接一个线程。`_limited(ip)` 先读失败次数，然后做一次约 50ms 的 scrypt，失败后才 `_fail(ip)`。N 个并发请求会全部通过 `_limited`，再各自做 scrypt，所以每个 10 分钟窗口实际能试的次数大约等于攻击者的并发数，而不是 5 次。本地实测：25 个并发线程在一个窗口里送进了 18 次错误口令（应为 5 次）。另外：
  - `_sessions` 和 `_failures` 两个 dict 被多个线程读写却没有加锁；`_ensure` 在会话数超过 1000 时对 `_sessions` 调 `min(...)`，并发插入时可能抛 `RuntimeError: dictionary changed size during iteration`。
  - 每次 scrypt（N=2^14，r=8）大约占 16MB 内存，并发没有上限。同一台局域网机器可以靠大量并发登录把进程内存打满。
- 规格要求「login rate limiting」，现在这个限速在并发下基本无效。
- 建议：
  - 加一把 `threading.Lock`，把「检查加预记一次失败」做成原子操作：进入时先在锁内 `_limited` 并 `append(now)`；登录成功后在锁内 `pop(ip)` 清空。这样正在进行中的尝试也算进配额。
  - scrypt 校验外面套一个 `threading.BoundedSemaphore(2)`（或者用全局锁串行化），限制并发和内存。
  - `_sessions` 的读写和淘汰也放进同一把锁（或单独一把锁）。
- 测试：用 `make_server("127.0.0.1", 0)` 起真实服务，开 20 个线程同时 POST 错误口令，断言 401 的次数 ≤ `LOGIN_LIMIT`。

### B2. Docker 镜像以 root 运行

- 位置：`Dockerfile:4-20`（全文没有 `USER`）
- 问题：容器进程是 root，`/data` 里的 `master.key` 和 `secrets.enc` 属于 root。控制台是纯标准库 HTTP 服务，又对局域网开放；一旦出现任何代码执行类漏洞，攻击者在容器里就是 root。审查要求里明确写了「非 root」。
- 建议：

  ```dockerfile
  RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin inkpost \
   && mkdir -p /data && chown inkpost:inkpost /data && chmod 700 /data
  USER inkpost:inkpost
  VOLUME ["/data"]
  ```

  `mkdir/chown` 必须写在 `VOLUME` 之前，这样新建的命名卷才会继承属主。README 的 Docker 一节再补一句：如果用 bind mount 映射 `/data`，宿主目录需要 `chown 10001`。

### B3. compose 示例没有用 secrets；控制台端口发布在所有网卡上，而 Docker 可能让「仅限局域网」检查失效

- 位置：`docker-compose.example.yml:19-25`、`README.md:278-302`、`src/inkpost/console.py:47-55`、`src/inkpost/console.py:83-87`
- 问题：
  1. 规格的 Packaging 一节要求 compose 示例带 secrets，主密钥来源要支持「Docker secret（`/run/secrets/...`）」。现在 `INKPOST_ADMIN_PASSWORD` 和 `INKPOST_MASTER_KEY` 都是普通环境变量：`docker inspect`、`/proc/1/environ`、以及任何把环境变量打进日志的工具都能看到。代码已经支持 `INKPOST_ADMIN_PASSWORD_FILE` 和 `INKPOST_MASTER_KEY_FILE`，只是示例没用。
  2. `ports: "8080:8080"` 会把控制台发布到宿主所有网卡；在 VPS 上，这就是公网。此时唯一的防线是 `client_is_private(self.client_address[0])`，但在几种常见的 Docker 部署里，容器看到的来源地址是网关地址（`172.17.0.1`、`192.168.65.1` 之类的私网地址），而不是真实客户端地址：Docker Desktop（macOS/Windows）、rootless Docker（默认 port driver）、经 `docker-proxy` 转发的连接（例如 IPv6 客户端访问只有 IPv4 的容器）、前面再挂一层反向代理。这些情况下，公网请求都会被当成局域网请求放行，而 README 第 278/280 行却告诉用户「控制台默认拒绝」公网来源。代码不读 XFF 本身是对的（不能被伪造），但也意味着「仅限局域网」这个检查在上述部署下静默失效。
- 建议：
  - compose 改为 secrets：

    ```yaml
    services:
      inkpost:
        ports:
          - "${INKPOST_LAN_IP:?set your LAN IP}:8080:8080"   # console: LAN address only
          - "8000:8000"
        environment:
          INKPOST_DATA_DIR: /data
          INKPOST_ADMIN_PASSWORD_FILE: /run/secrets/inkpost_admin_password
          INKPOST_MASTER_KEY_FILE: /run/secrets/inkpost_master_key
        secrets: [inkpost_admin_password, inkpost_master_key]
    secrets:
      inkpost_admin_password:
        file: ./secrets/admin_password.txt
      inkpost_master_key:
        file: ./secrets/master_key.b64
    ```

    （`secrets/` 已被 `.gitignore` 和 `.dockerignore` 排除。）
  - README 的「局域网」和「Docker」两节写明：控制台端口应只绑定到局域网 IP；在 Docker Desktop、rootless、反向代理后面，应用层的来源 IP 检查看不到真实客户端，不能依赖它。
  - 可选：`master_key_from_env` 在两个变量都没设时，再看一下 `/run/secrets/inkpost_master_key` 是否存在。

### B4. 从控制台存入的账号被 MCP 使用这条主路径没有测试；MCP 的有效 token 也没有走 HTTP 的正向测试

- 位置：`src/inkpost/service.py:531-553`（`_account_list`、`_lookup`、`_secret`、`_note_auth`）、`src/inkpost/directory.py:15-34`、`tests/test_mcp_auth.py:52-77`
- 问题：
  - 全部测试里没有出现过 `AccountDirectory`、`from_vault` 或 `MailService(..., directory=...)`（已用 grep 确认）。也就是说：「控制台存的授权码被 MCP 工具解密并用来登录」「使用中登录失败时把账号标红」（规格原文是 login failure on use **or** re-test，现在只测了 re-test）「config.toml 和控制台 id 冲突时报错」这三件事都没有测试。这正是本功能的核心路径。
  - `test_mcp_auth.py` 只测了缺 token、错 token、吊销后是 401，没有测有效 token 能通过 HTTP 应用（只直接调了 `verify_token`）。如果以后接线错成「永远拒绝」，测试照样全绿。
- 建议补测试：
  1. `DataStore` 里存一个 `from_vault` 账号，配 `FakeImap`，用 `MailService(config, imap_factory=..., directory=AccountDirectory(config, store))` 调 `list_folders`：断言 fake 收到的 password 是存进去的授权码，`list_accounts` 输出不含授权码，`store.record(id).status == "ok"`。
  2. 同样的配置下让 `FakeImap.login_error` 抛 `AuthFailed`：断言 `status == "auth_failed"`，错误消息里没有授权码；再渲染 `render_home`，断言该行带 `is-failed`。
  3. config.toml 和数据目录里有同一个 id 时，`AccountDirectory.accounts()` 抛 `ConfigError`。
  4. 在 `test_mcp_auth.py` 里用有效 token 发 `initialize`（headers 里加 `accept: application/json, text/event-stream`），断言状态码不是 401。

---

## 建议修

### S1. 设置口令时 `strip()`，登录时不 `strip()`：首尾带空格的口令会把管理员锁在门外

- 位置：`src/inkpost/vault.py:249-251`（`set_admin_password` 里 `hash_password(password.strip())`）、`src/inkpost/vault.py:253-257`、`src/inkpost/vault.py:211-215`、`src/inkpost/console.py:268`
- 问题：setup 页的 `_password_problem` 校验的是原文，存哈希时却存了 `strip()` 之后的值；登录时 `verify_password(password, ...)` 用的是原文。本地实测：`set_admin_password("  spaced-password ")` 之后，`admin_password_ok("  spaced-password ")` 返回 False。setup 完成后会直接进入已登录状态，所以用户要到下次登录才发现进不去，只能删 `admin.json` 或者改环境变量。`INKPOST_ADMIN_PASSWORD` 带首尾空格时也是一样。
- 建议：两边统一。最简单的做法是 `set_admin_password` 不再 `strip()`（`_password_problem` 已经拒绝了 CR/LF/NUL）；环境变量和文件只去掉结尾的换行（`rstrip("\r\n")`）。补一个测试：带首尾空格的口令设置之后能登录。

### S2. 首次设置口令可以被局域网里的人抢先

- 位置：`src/inkpost/console.py:162-168`、`src/inkpost/console.py:224-251`、`Dockerfile:20`
- 问题：没有设置管理员口令时，同一局域网（或者 B3 描述的 Docker 场景下的任何人）谁先打开 `/setup`，谁就成为管理员，然后可以生成 MCP token。compose 示例强制要求 `INKPOST_ADMIN_PASSWORD`，所以那条路径没问题；但单独 `docker run -p 8080:8080` 这个镜像，或者 `inkpost up --console-host 0.0.0.0`，都会开着设置页等人来抢。
- 建议：首次启动、未设置口令时，生成一个一次性的 setup code（`secrets.token_urlsafe(16)`），打印到 stderr 或容器日志；`/setup` 必须填这个 code（用常数时间比较）。另一个办法是只允许 loopback 来源访问 `/setup`。README 写明：容器场景首选 `INKPOST_ADMIN_PASSWORD_FILE`。

### S3. 编辑账号时，新填的授权码测试失败会把账号标红，但旧授权码可能仍然有效

- 位置：`src/inkpost/console.py:329-334`
- 问题：`_update` 捕获 `AuthFailed` 后无条件 `set_status(current.id, "auth_failed")`。如果用户只是新输入的授权码打错了，已存的旧码没有被替换，账号其实还能正常用，页面却标红，容易误导用户去重新生成授权码。
- 建议：只有在用已存授权码做探测失败时（`supplied` 为 False）才写 `auth_failed`。

### S4. 每次 MCP 工具调用都会重写 `accounts.json`

- 位置：`src/inkpost/service.py:445`、`src/inkpost/service.py:513`、`src/inkpost/service.py:548-553`、`src/inkpost/vault.py:306-338`
- 问题：`_note_auth(ok=True)` 在每次成功登录后调用 `set_status(..., "ok")`，而 `set_status` 只要找到账号就重写文件（atomic write、fsync、chmod），哪怕状态没变。一个 search 加 read 的会话就是多次加锁和 fsync。另外，它和控制台的 `_update` 之间有「先读后写」的覆盖：`_update` 读到的 status 可能已经过时，保存时会把 MCP 刚写入的状态覆盖掉。
- 建议：`set_status` 里如果 `item.status == status` 就直接返回、不写文件。

### S5. `account add` 默认不检查 config.toml 里的 id，冲突后 `inkpost up` 会起不来、所有工具都会失败

- 位置：`src/inkpost/cli.py:201-204`、`src/inkpost/directory.py:15-27`、`src/inkpost/cli.py:162-163`
- 问题：不带 `--config` 时 CLI 不检查重名；之后用 `inkpost up --config config.toml` 启动，会在 `directory.accounts()` 抛 `ConfigError` 直接退出。如果是在运行中通过其他进程写入的，那么之后每一次工具调用都会因为 `accounts()` 抛错而失败。
- 建议：`account add` 在没有 `--config` 但当前目录有 `config.toml` 时也检查一次；或者 `AccountDirectory` 遇到重名时跳过控制台那一份并记录警告，而不是让所有账号都不可用。控制台编辑页同理（现在只在新建时检查 `_reserved`）。

### S6. 未登录的会话可以把管理员会话挤掉

- 位置：`src/inkpost/console.py:477-485`
- 问题：每次 `GET /login` 都会新建一个匿名会话；超过 1000 个就淘汰最早的会话，而不区分是否是管理员会话。局域网里任何人刷 1000 次 `GET /login`，就能反复把管理员踢下线。
- 建议：匿名（CSRF-only）会话和管理员会话分池存放，或者优先淘汰 `admin=False` 的会话；匿名会话的 TTL 缩短到 15 分钟。

### S7. 自动生成的主密钥和密文放在同一个卷里，需要在文档里讲清楚

- 位置：`src/inkpost/vault.py:238-240`、`README.md`（主密钥一节）
- 问题：符合规格，但用户应该知道：`/data` 整卷被备份或拷走，等于授权码明文泄露；加密只防「只拿到 `secrets.enc`」这种情况。
- 建议：README 加一句「推荐用 `INKPOST_MASTER_KEY_FILE` / Docker secret 把主密钥放在 `/data` 之外；备份 `/data` 时不要连同 `master.key` 一起放在同一个地方」。

### S8. 测试覆盖的其他空白

- 位置：`tests/test_console.py`
- 问题和建议：
  - CSRF 只测了 `/setup` 和 `/login`。已登录状态下，`/accounts`、`/accounts/<id>`、`/accounts/<id>/delete`、`/accounts/<id>/retest`、`/tokens`、`/tokens/<id>/revoke`、`/logout` 不带 csrf 或者 csrf 错误时都应该返回 403，建议用参数化测试覆盖。
  - 删除账号没有测试：应断言删除后 `record` 是 None，并且 `get_secret` 抛错（即 `secrets.enc` 里也删了）。
  - 没有 XSS 测试：`address` 校验允许 `<script>alert(1)</script>@x.com`（不含空格），建议存一个这样的地址，断言首页和编辑页只出现 `&lt;script&gt;`。
  - `apply_admin_env`（环境变量和 `_FILE` 两种）、`INKPOST_MASTER_KEY_FILE` 都没有测试。
  - custom provider 的 host/port 表单路径没有测试；改 host 后必须重新探测（`_needs_probe`）也没有测试。
  - `test_console.py:358` 的 `assert "设置" not in body or "登录" in body` 几乎恒为真，建议改成断言确切的标题。

---

## 以后再说

### L1. 私网判定用的是 `ipaddress.is_private`，范围比「局域网」宽

- 位置：`src/inkpost/console.py:47-55`
- 说明：在 3.11 上，`198.18.0.0/15`、`192.0.0.0/24`、Teredo `2001::/32` 都会被判为 private。Teredo 地址理论上可以从公网到达双栈主机。建议改成显式白名单：`127.0.0.0/8`、`10/8`、`172.16/12`、`192.168/16`、`169.254/16`、`::1`、`fc00::/7`、`fe80::/10`（再加上 IPv4-mapped 的处理）。可选再加一个 `--console-allow CIDR`。

### L2. 控制台 HTTP 服务的健壮性

- 位置：`src/inkpost/console.py:108-147`
- 说明：Handler 没有设 `timeout`，慢速连接（slowloris）会一直占着线程；`request_queue_size` 是默认的 5，突发并发会直接 `ECONNRESET`（探测时观察到）。`_failures` 按 IP 无限增长。`_announce_console` 提示了 `::`，但 `ThreadingHTTPServer` 是 AF_INET，绑定 `::` 会失败。建议设置 `timeout = 30`、`request_queue_size = 64`，定期清理过期的 `_failures`，IPv6 时用 `address_family = AF_INET6`。

### L3. scrypt 参数偏低

- 位置：`src/inkpost/passwords.py:11-13`
- 说明：N=2^14 是 Python 文档的示例值，OWASP 对 scrypt 的建议是 N=2^17、r=8、p=1。B1 加了并发上限之后，可以把 N 提到 2^17（需要传 `maxmem=256 * 1024 * 1024`）；`verify_password` 已经按存储里的参数校验，旧哈希不受影响。

### L4. `INKPOST_MASTER_KEY_FILE` 只拒绝 world-writable，不拒绝 world-readable

- 位置：`src/inkpost/vault.py:175-191`
- 说明：Docker secrets 默认是 0444，所以不能一律要求 600，这个取舍是合理的。非 Docker 场景下，可以在文件对 other 可读时打一条警告。

### L5. `set_admin_password` 不在文件锁里

- 位置：`src/inkpost/vault.py:249-251`、`src/inkpost/vault.py:547-557`
- 说明：`console` 和 `serve` 两个进程同时启动并都设置了 `INKPOST_ADMIN_PASSWORD` 时，会同时写同一个 `.admin.json.tmp`，后执行 `os.replace` 的一方可能抛 `FileNotFoundError` 导致启动失败。概率很低，套上 `_locked()` 就能解决。

### L6. 对垃圾箱自移的判定是精确字符串比较

- 位置：`src/inkpost/service.py:350`
- 说明：对 126/163/QQ 足够。在 `INBOX.Trash` 这类命名空间、且服务器对 `INBOX` 前缀大小写不敏感的场景下（例如 Dovecot），传 `inbox.Trash` 会绕过这个检查。不过最坏结果也只是「移到自己」，不会造成永久删除。以后可以在比较时对 `INBOX` 前缀做大小写归一。

### L7. 其他

- 删除账号和吊销 token 没有二次确认，误点就会直接删掉授权码（`console_pages.py:298-301`、`:311-314`）。可以加一个 `onsubmit="return confirm(...)"`。
- custom provider 允许任意 host:port，管理员可以借探测功能扫描内网（`vault.py:124-131`）。仅管理员可用，可以接受，记录在案即可。
- `AuthSettings(issuer_url="http://127.0.0.1", resource_server_url=None)`（`server.py:41-45`）只是占位；以后做 OAuth 时，需要补 RFC 9728 的 protected-resource metadata。
- `ImaplibConnection.login` 把所有 `IMAP4.error` 都当成 `AuthFailed`（`imap_client.py:57-65`），QQ 的「登录频率受限」这类暂时性错误也会把账号标红。可以接受，重测一次就能恢复。
