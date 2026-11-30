# OAuth 授权服务器安全审查（Opus）

- 范围：相对 `3961bd5` 的未提交改动，重点 `src/inkpost/oauth.py`、`throttle.py`、`mcpauth.py`、`server.py`、`cli.py`、`console*.py`、`tests/test_oauth.py`；对照 `docs/spec.md`「OAuth」一节。
- SDK：`mcp 2.3.0`、`uvicorn 0.55.0`、`starlette 1.10.0`（`.venv`）。
- 实测方式：临时数据目录 + `inkpost up --host 127.0.0.1 --port 18765`，`INKPOST_PUBLIC_URL=http://127.0.0.1:18765`，口令走环境变量；curl / 小脚本完成 DCR → authorize → consent → token → /mcp → refresh → 重放 → 吊销。同意页的 CSP 行为用本机无头 Edge（Chromium 158，临时 profile，只访问 127.0.0.1/localhost）验证。实例、浏览器、临时目录都已清理，仓库里没有留下文件。
- `pytest tests/test_oauth.py`：5 passed。

## 结论速览

已确认正常的部分：

- Grok/Cursor 形态的 DCR（`token_endpoint_auth_method: none`，三个 redirect_uri，不带 `application_type`）返回 201，不发 secret。
- AS 元数据里 `registration_endpoint`、`code_challenge_methods_supported: ["S256"]`、`token_endpoint_auth_methods_supported` 含 `none`、`grant_types_supported`、`scopes_supported: ["mail"]` 都有。两个 PRM 路径都返回 200，401 带 `resource_metadata="{public_url}/.well-known/oauth-protected-resource"`。
- `plain` 和缺失 `code_challenge` 都会被拒。`redirect_uri` 精确匹配（多一个尾斜杠也拒），不匹配时返回 400，不跳转。
- 授权码只能用一次，绑定 client、redirect、PKCE、resource（换 client、换 redirect、错 verifier、错 resource 都拒）。
- refresh 会轮换，用已轮换的 refresh 会让整族失效（新 AT 也立刻 401）。refresh token 不能当 Bearer 用。
- 控制台吊销（`revoke_client`）立即生效，其他客户端不受影响。
- `oauth.json` 只存 code/AT/RT 的 SHA-256。`public_url` 未配时 `/register` 返回 404（测试覆盖了）。`state` 原样透传（含 `<x>`）。同意页对 client_name/redirect 做了转义，带 `X-Frame-Options: DENY` 和 `frame-ancestors 'none'`，CSRF 是双提交 + 服务端存哈希，失败后会轮换。

但有 4 个阻塞问题：两个让 Grok/Cursor 实际连不上，两个让公网上的同意口令和服务可用性失守。

---

## 必须修（阻塞）

### B1. 同意页的 CSP `form-action 'self'` 会拦掉同意后跳回客户端的 302，Chrome/Edge 里授权走不通

- 位置：`src/inkpost/oauth.py:78-87`（`_FRAME_HEADERS`），`oauth.py:887-888`（`_html`），`oauth.py:842-843`（同意后的 `RedirectResponse`）。
- 问题：Chromium 在表单提交后的重定向链上也执行 `form-action`。同意页 POST `/oauth/consent` 后，服务端返回 302 到 `cursor://…`、`https://www.cursor.com/…` 或 `http://localhost:8787/callback`，这些地址都不是 `'self'`，浏览器直接拦下。
- 实测（无头 Edge 158）：POST 到了服务端，日志里是 `POST /oauth/consent 302`，授权码已经签发，pending 也已删除。浏览器控制台报 `Sending form data to 'http://127.0.0.1:18765/oauth/consent' violates the following Content Security Policy directive: "form-action 'self'". The request has been blocked.`，页面停在同意页，回调没发出。用户重试只能从客户端重新开始，而上一张授权码会一直留在存储里（见 B3 不清理）。
- 影响：Cursor 用系统浏览器（多数是 Chrome/Edge）。Grok Bot 让用户在浏览器里点同意，情况一样。OAuth 主流程在主流浏览器里不可用。Firefox/Safari 没测。
- 建议：
  - 按这次请求的 redirect_uri 动态生成 `form-action`：`'self'` 加上 redirect 的 origin（https 和 loopback http 用 `scheme://host:port`，自定义 scheme 用 `cursor:` 这样的 scheme-source）。只把当前 pending 的 redirect 放进去，不要放整个客户端的列表。
  - 或者同意后返回 200 页面，用一个普通链接或 `<meta http-equiv=refresh>` 跳过去，不再依赖表单后的 302。
  - 测试里断言同意页 CSP 包含该 redirect 的 origin 或 scheme。

### B2. 口令限速按 `request.client.host` 计数：同机反代时可以用伪造的 XFF 绕过；跨主机或 Docker 反代时公网任何人都能把管理员锁在门外

- 位置：`src/inkpost/oauth.py:798-802`，`src/inkpost/cli.py:293-294`（`uvicorn.run(app, host=host, port=port)`，没有设置 `proxy_headers` 或 `forwarded_allow_ips`），`src/inkpost/throttle.py:27-37,52-60`。
- 问题 a，绕过：uvicorn 默认 `proxy_headers=True`，`FORWARDED_ALLOW_IPS` 默认是 `127.0.0.1,::1`。只要直连对端是 loopback，`X-Forwarded-For` 就被当成真实来源。以下部署都满足这个条件：同机 nginx/Caddy、frp/ssh -R/cloudflared/tailscale funnel 隧道、同一 network namespace 的 sidecar。如果这一跳不覆盖 XFF（隧道普遍不覆盖），攻击者每次换一个 XFF，就能拿到一个新的计数桶。
  - 实测：同一 IP 第 5 次失败后返回 429。之后每次请求换一个 `X-Forwarded-For: 203.0.113.N`，连续 12 次都是 401，从未 429，日志记的也是伪造的 IP。同意口令是公网上唯一的门槛，而环境变量设置的口令没有长度下限（`vault.py:217-240`，控制台设置时才要求至少 8 位）。
- 问题 b，误锁：Docker 部署（`Dockerfile` 绑 0.0.0.0）或跨主机反代时，对端是代理或网关 IP，所有公网访问者共用一个桶，任何人每 10 分钟错 5 次就能让同意页一直 429。更严重的是计数器在同意页和控制台之间共享。README 也写了 Docker Desktop、rootless Docker、docker-proxy 下控制台看到的同样是网关地址（如 `192.168.65.1`、`172.17.0.1`），所以公网攻击者还能顺带锁死局域网控制台登录。
  - 实测：同意页从 127.0.0.1 失败 5 次后，控制台 `POST /login` 用正确口令也返回 429。
- 附带问题：`_consent_post` 是同步函数，在事件循环线程里直接跑 scrypt（N=2^14）并阻塞地获取 `BoundedSemaphore`。并发的同意请求，或控制台正占着两个 slot，都会卡住整个 MCP 端口。
- 建议：
  1. `uvicorn.run(..., proxy_headers=False)`，或者用显式配置 `trusted_proxies`（默认为空）来设置 `forwarded_allow_ips`。不配就不信任任何 XFF。
  2. 同意页和控制台分开计数。至少把 key 改成 `consent:{ip}` 和 `console:{ip}`。spec 里「共用计数」那句要改，理由是跨端口共享会把公网 DoS 传到局域网控制台。
  3. 同意页再加一个全局失败预算，例如每小时最多 20 次，与 IP 无关。超出后进入指数退避或必须到控制台解锁，并且写一条告警日志。这样每 IP 计数被绕过时还有底线。
  4. 环境变量设置的口令也执行至少 8 位（建议 12 位）的规则。
  5. scrypt 和文件读写放到线程池（`anyio.to_thread.run_sync`），信号量用非阻塞的方式获取，拿不到就直接返回 429/503。

### B3. 开放 DCR 和匿名 `/authorize` 可以无限写盘，记录从不清理，每个请求都全量读写一个 JSON，存储和可用性都能被打垮

- 位置：`src/inkpost/oauth.py:520-527`（`register_client` 没有任何限额），`oauth.py:529-550`（每次 `/authorize` 写一条 pending，不需要鉴权），`oauth.py:216-221`（`_change` 每次都读、解析、整体重写并 fsync），`oauth.py:264-269,617-618`（每个合法的 `/mcp` 请求都 `touch` 一次，也就是写一次），`oauth.py:293-352`（pending、codes、access、已用 refresh 都不按过期清理），`console.py`（`_oauth_rows` 把所有客户端列到首页）。
- 实测：
  - 40 个各 200 KB `client_name` 的注册，0.5 秒全部 201。单个 900 KB 的注册也能通过（SDK body 上限 4 MiB）。
  - 300 个匿名 `/authorize` 全部 302，每个都写了 pending，耗时逐渐变长。
  - `oauth.json` 涨到 9.6 MB 后，每个合法的 `/mcp` 请求中位数约 30 ms，且随文件大小线性变慢。没走完的授权码（例如 B1 的情况）永远留着。
- 攻击场景：不需要任何凭据，循环 `POST /register`（每次接近 4 MB）加 `GET /authorize`，几分钟就能写出 GB 级文件，把数据卷塞满，主密钥、令牌、账号文件都在这个卷上。同时每个 MCP 请求都要读写整份文件，事件循环被同步 IO 卡住，相当于拒绝服务。控制台首页也会渲染全部恶意客户端。
- 建议：
  1. `/register` 自己限制 body（例如 8 KB）和字段长度：`client_name` 不超过 64 字符，`redirect_uris` 不超过 5 个且每个不超过 512 字符，忽略或拒绝 `logo_uri`、`jwks` 等用不到的字段。
  2. 客户端总数设上限（例如 50）。从未完成授权的客户端 24 小时后清理。`/register` 和 `/authorize` 按 IP 限速，再加全局限速。
  3. 每个客户端最多 N 条 pending（例如 5 条，超出时淘汰最旧的）。每次写入时清理过期的 pending、codes、access，以及过期或很早以前已用掉的 refresh（重放检测保留到这一族最后一个 RT 过期即可）。
  4. `touch` 改成同一客户端每分钟最多写一次，或者只在内存里记录、定期落盘。
  5. 中期改用 SQLite，或至少把存储操作放进线程池，避免在事件循环里同步 IO。

### B4. 绑定 `127.0.0.1` 再接同机反代时，`/mcp` 一律返回 421：OAuth 能走完，MCP 用不了

- 位置：`src/inkpost/oauth.py:952-969`（`build_mcp_app` 没有传 `transport_security`），`src/inkpost/cli.py:293`。SDK 里 `lowlevel/server.py` 在 `host in ("127.0.0.1","localhost","::1")` 时会自动开启 DNS rebinding 保护，`allowed_hosts` 只有 loopback。
- 实测：带合法 AT 请求 `/mcp`，Host 为 127.0.0.1 时返回 200。改成 `Host: mail.example.com`（反代保留 Host 的常见写法）就返回 421。`/register`、`/token` 这些路由不经过这层检查，所以看起来授权成功了，但 Grok 一连 `/mcp` 就失败。
- 场景：README 里的示例正是 `inkpost serve --transport http --host 127.0.0.1`。最常见的非 Docker 部署（nginx 在同一台机器上）会踩到这个问题。Docker 下绑 0.0.0.0 不会 421，但完全没有 Host/Origin 校验。
- 建议：配置了 `public_url` 时显式传 `TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=[<public host[:port]>, "127.0.0.1:*", "localhost:*", "[::1]:*"], allowed_origins=[<public origin>, "http://127.0.0.1:*", "http://localhost:*"])`，不管绑定在哪个地址都启用。测试改用 `https://mail.example.com` 这类非 loopback 的 `PUBLIC`，并带上真实的 Host 头。现在测试用 `http://127.0.0.1:8765` 当 public_url，正好把这个问题遮住了。

---

## 建议修

### S1. issuer 尾斜杠不一致；`/mcp` 路径的 PRM 缺字段
- 位置：`oauth.py:632`（`AnyHttpUrl(self.public_url)` 会序列化成 `http://host/`），`server.py:47`（SDK 生成的 `/.well-known/oauth-protected-resource/mcp` 用 `issuer_url=origin`）。
- 实测：AS 元数据的 `issuer` 是 `http://127.0.0.1:18765/`；根路径 PRM 的 `authorization_servers` 是 `["http://127.0.0.1:18765/"]`；`/mcp` 路径 PRM 是 `["http://127.0.0.1:18765"]`，而且缺 `scopes_supported` 和 `resource_name`。
- 场景：严格按 RFC 8414 §3.3 做字符串比较的客户端，如果从 `/mcp` 路径的 PRM 出发，会因为 issuer 不一致拒绝元数据。
- 建议：issuer 统一用不带尾斜杠的字符串（OAuthMetadata 有 `url_preserve_empty_path`，直接传 `str`，或用 `model_validate` 构造）。用同一个 handler 覆盖 SDK 的 `/mcp` 路径 PRM 路由，让两个路径返回完全一样的文档。加一条测试：两份 PRM 一致，且 `authorization_servers[0] == metadata["issuer"]`。

### S2. 授权端点的错误重定向可以被当作开放跳转
- 位置：SDK `AuthorizationHandler.error_response`，以及 `oauth.py:532-533`。
- 实测：`/authorize?client_id=<自注册>&redirect_uri=<已注册>&scope=admin` 直接 302 到注册的 redirect，不需要用户操作。由于 DCR 开放、任何 https 地址都能注册，攻击者可以拿 `https://mail.example.com/authorize?...` 当可信域名的跳板（RFC 9700 §4.11.2）。
- 建议：同意之前出现的错误（scope、resource 等）对从未授权过的客户端返回本地错误页，不跳转。或者至少在 `/authorize` 上加 B3 的限速，并记录日志。

### S3. 同意页容易被钓鱼：client_name 是自报的
- 位置：`console_pages.py:141-175`，`oauth.py:746-752`。
- 场景：攻击者注册 `client_name="Cursor"`、redirect 设为 `https://cursor-auth.evil/cb`，把同意链接发给管理员，管理员看到 “Cursor” 就输了口令，攻击者拿到全邮箱权限的令牌。
- 建议：标明「名称由客户端自行填写，未经验证」；突出显示 redirect 的主机名（或 scheme）；对非 loopback、非已知回调（`cursor://anysphere.cursor-mcp`、`www.cursor.com`、Grok 的回调域名）显示醒目警告；显示注册时间。可以加配置项 `oauth.allowed_redirect_hosts`，配置后其他主机一律拒绝注册。

### S4. 授权码被重复使用时，没有吊销用它换出的令牌
- 位置：`oauth.py:344-352,562-576`。
- 说明：OAuth 2.1 §4.1.3 要求（SHOULD）在授权码被重复使用时吊销基于它签发的令牌。现在第二次使用只返回 `invalid_grant`，已经签发出去的令牌照常有效。
- 建议：已消费的码保留 digest 和 `family_id` 直到过期；再次出现时调用 `_drop_family`。

### S5. `/revoke` 对 public client 返回 400；吊销范围过大
- 位置：SDK `RevocationRequest.client_secret: str | None` 没有默认值（实际是必填）；`oauth.py:627-629`。
- 实测：按 RFC 7009 只发 `token` 和 `client_id` 时返回 `400 client_secret: Field required`，加上 `client_secret=` 空串才是 200。元数据里却宣称 `revocation_endpoint_auth_methods_supported` 包含 `none`。另外，吊销一个令牌会清掉这个客户端的所有家族。
- 建议：自己包一层 `/revoke` handler，补上空的 `client_secret`，或者自己实现。只吊销该令牌所在的家族。

### S6. 缺 `code_challenge_method` 时按 S256 处理
- 位置：SDK `AuthorizationRequest.code_challenge_method` 默认值是 `"S256"`。
- 说明：缺 method 时服务端按 S256 校验，所以是失败安全的，但不满足「不允许缺失」的要求。`code_challenge` 的格式也没有校验。
- 建议：在 `authorize()` 或包装路由里要求显式传 `S256`，并校验 `^[A-Za-z0-9_-]{43}$`。

### S7. redirect URI 用黑名单，有漏网的情况
- 位置：`oauth.py:74-76,124-138`。
- 实测：以下都被接受：`intent://x#Intent;scheme=http;end`（Android Chrome 会按 intent 打开 http 或任意 App，而且带 fragment）、`view-source:https://evil.com`、`ftp://evil.com/`、`x-javascript:1`。
- 建议：拒绝任何带 fragment（RFC 6749 §3.1.2）或 userinfo 的地址；黑名单补上 `intent`、`view-source`、`ftp`、`ws`、`wss`、`chrome`、`edge`、`jar`、`mailto`、`tel`、`sms`；自定义 scheme 限制为 `^[a-z][a-z0-9+.-]*$`。

### S8. 机密客户端的 secret 明文落盘，而且这个功能其实用不到
- 位置：`oauth.py:223-231`（`model_dump` 原样存了 `client_secret`）；`oauth.py:640-649` 宣称支持 `client_secret_post` 和 `client_secret_basic`。
- 实测：DCR 不传 `token_endpoint_auth_method` 时，SDK 默认按 `client_secret_post` 处理并签发 secret，`oauth.json` 里存的是明文。
- 建议：Grok 和 Cursor 都是 public client。直接拒绝非 `none` 的注册，元数据只宣称 `none`。如果要保留机密客户端，就存 secret 的哈希，并自己实现 ClientAuthenticator。

### S9. CSRF cookie 没有 `Secure`，也没用 `__Host-` 前缀
- 位置：`oauth.py:754-761,816-823`。
- 建议：`public_url` 是 https 时设 `secure=True`，并改名为 `__Host-inkpost_oauth_csrf`（这个前缀要求 `path="/"`）。

### S10. `load_access_token` 遇到 resource 不匹配时仍返回 AccessToken
- 位置：`oauth.py:608-616`。
- 说明：现在依赖 SDK 的 `BearerAuthBackend(validate_token_resource=True)` 兜底。`/revoke` 等其他调用方会把这样的令牌当成有效的。
- 建议：不匹配时直接返回 `None`（纵深防御）。

### S11. `public_url` 带路径时被接受，但路由挂在根上
- 位置：`oauth.py:103-121`。
- 说明：`https://x.com/inkpost` 能通过 `validate_issuer_url`，但 RFC 8414 和 9728 要求的 well-known 路径（`/.well-known/oauth-authorization-server/inkpost`）没有挂载，资源 `https://x.com/inkpost/mcp` 也不存在。
- 建议：path 不为空时拒绝并记录日志，或者完整支持前缀。

### S12. refresh 滑动续期，没有绝对上限
- 位置：`oauth.py:442-485`。
- 说明：每次轮换都把有效期重置为 30 天，所以只要 30 天内用过一次，一次授权就永久有效。
- 建议：家族加一个绝对寿命（例如 90 天），或者在控制台显示每个家族的首次授权时间。

---

## 以后再说

- L1. uvicorn 访问日志会记录 `/oauth/consent?txn=…` 以及 `/authorize` 的 `state` 和 `code_challenge`。txn 存活 10 分钟，单独拿到也不能用（还要口令），风险低。如果要收敛，可以关闭 access log 或对 query 脱敏。授权码、令牌、口令没有出现在日志里（已检查 `server.log`）。
- L2. `throttle_for` 只在同一进程内共享。`inkpost serve` 和 `inkpost console` 分开运行时并不共用计数，与 spec 的说法不一致（如果按 B2 改成分开计数，这条也就不成立了）。
- L3. refresh 之后旧 AT 在 1 小时内仍然有效，这是常规做法；如果需要，可以在轮换时作废同一家族的旧 AT。
- L4. `redirect_uri` 比较依赖 pydantic `AnyUrl` 的规范化（主机名大写也能匹配）。这符合 RFC 3986 的等价规则，可以接受，记录在案。
- L5. 首次注册后、管理员口令还没设置时，同意页只给「拒绝」按钮。这个行为合理，可以加一条测试。

---

## 测试覆盖评估（`tests/test_oauth.py`）

已覆盖：元数据字段、两个 PRM 路径、401 头、DCR 接受和拒绝、错 resource、同意页的 frame 头和转义、CSRF、错口令、state 透传、码一次性、refresh 轮换和重放、存储里没有明文令牌、控制台吊销、同意页和控制台共用计数、未配置 `public_url` 时不挂载。端到端主路径的覆盖是真实的。

没覆盖或被遮住的：

1. `PUBLIC = "http://127.0.0.1:8765"` 让 Host 校验（B4）和 issuer 一致性（S1）都测不到。至少再加一组 `https://mail.example.com` 的用例。
2. 没有 XFF 相关测试（B2-a），也没有「公网失败不应锁住控制台」的测试（B2-b）。现有测试反而把跨端口共享锁定当成了期望行为。
3. 没有测同意页 CSP 是否允许跳到 redirect（B1）。TestClient 不会执行 CSP，至少要断言头的内容。
4. 没有 DCR 和 `/authorize` 的大小、数量、频率限制测试，也没有过期清理测试（B3）。
5. 没有授权码重用后吊销令牌（S4）、public client 调 `/revoke`（S5）、缺 method（S6）、fragment 或 `intent:` redirect（S7）、机密客户端 secret 存储（S8）、授权端点错误重定向（S2）的测试。
6. 吊销只测了控制台那条路径，没测 RFC 7009 的 `/revoke` 端点。
