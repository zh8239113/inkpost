# Inkpost 阶段一代码审查（Opus）

审查范围：`/Volumes/MacSSD/projects/inkpost` 当前未提交代码（`src/`、`tests/`、`config.example.toml`、`.gitignore`、`pyproject.toml`），对照 `docs/spec.md`。只读审查，未连接任何真实邮件服务器，未读取任何凭据。

本地检查：

- `.venv/bin/pytest -q`：63 passed。
- `.venv/bin/ruff check .`：All checks passed。
- 运行环境：CPython 3.11.15，mcp 2.3.0。

总体评价：结构清晰，主要安全要求大多做对了：全程使用 UID 命令；`validate_fetch_items` 强制 `BODY.PEEK`；读操作用 EXAMINE（`readonly=True`）；没有 `expunge()`/`close()`；没有 UIDPLUS 时直接拒绝；`send_email` 默认根本不注册，服务层还有第二道检查；附件写入用 `O_EXCL|O_NOFOLLOW`；错误路径统一用 `from None` 加 `scrub`；配置拒绝内联密码字段；`.gitignore` 覆盖了 `config.toml`、`.env*`、`secrets/`。网易 IMAP ID 在 LOGIN 之后、任何 LIST/SELECT 之前发送，modified UTF-7 的中文、`&-`、增补平面字符（emoji）往返都正确。

但有 3 个阻塞问题，其中第 1 个是凭据泄露级别的。

---

## 必须修（阻塞）

### B1. IMAP/SMTP 的 TLS 不校验证书和主机名，授权码可被中间人截获

- 位置：`src/inkpost/imap_client.py:46`、`src/inkpost/smtp_client.py:24`
- 问题：`imaplib.IMAP4_SSL(host, port, timeout=...)` 和 `smtplib.SMTP_SSL(host, port, timeout=...)` 都没有传 SSL context。在 CPython 3.11 里，它们这时会调用 `ssl._create_stdlib_context()`，而这个函数就是 `_create_unverified_context`（已核实：本机 3.11.15 的 `ssl.py:842`、`imaplib.py:828`、`smtplib.py:1047`）。结果是 `CERT_NONE`、`check_hostname=False`：任何能劫持网络的人（公共 Wi‑Fi、恶意 DNS）都能冒充 `imap.126.com`，拿到 LOGIN 里的明文授权码和全部邮件。这比日志泄露更严重，而且 README 写的是 “implicit TLS / SSL”，用户会以为连接是安全的。
- 建议：
  - `imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=timeout)`
  - `smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=timeout)`
  - 可选：把 `minimum_version` 设为 `TLSVersion.TLSv1_2`。不要提供“关闭校验”的配置项；如果以后 custom provider 需要自签证书，用 `ca_file` 配置，而不是关掉校验。
- 测试：monkeypatch `imaplib.IMAP4_SSL` / `smtplib.SMTP_SSL`，断言收到的 context 满足 `verify_mode == ssl.CERT_REQUIRED` 且 `check_hostname is True`。现在没有任何测试覆盖 `connect()`。

### B2. 中文头部解码绕过了 gbk/gb18030 回退：主题、发件人、附件名会乱码，网易本地关键词搜索因此漏匹配

- 位置：`src/inkpost/mimeutil.py:92-106`（`parse_message` 用 `policy.default`，`header_text` 只在结果里仍然残留 `=?` 时才走 `decode_rfc2047`）、`src/inkpost/mimeutil.py:160-162`（`attachment_meta`）、`src/inkpost/service.py:252-253`（下载文件名）、`src/inkpost/service.py:526-528`（`_filter_locally` 依赖 `header_text`）
- 问题：`policy.default` 在解析时就已经按声明的 charset 解码了 RFC2047 编码字，失败的字节会被替换成 `\ufffd`，不会抛错。所以 `_CHARSET_FALLBACKS`（gb18030/gbk）对头部永远不会生效。实测结果：
  - `Subject: =?gb2312?B?<"朱镕基" 的 GBK 编码>?=` 解码成 `'朱�F基'`。声明 gb2312、实际用 GBK 扩展字，是国内邮件（Foxmail、旧版 Outlook、网易自己的一些系统信）里非常常见的情况。
  - 未编码的 8-bit GBK 头（`Subject: <GBK 原始字节>`）解码成 `'��Ʊ֪ͨ'`。
  - 附件名 `filename="<GBK 原始字节>.xls"` 变成 `'����.xls'`，下载后的文件名就是乱码。
  
  对网易账号来说，sender/subject 搜索是在本地对 `header_text` 做子串匹配（规格明确要求这样做），乱码会让搜索直接漏掉这些邮件。规格里写的 “charsets (gbk/gb18030/gb2312 fallbacks)” 实际上没有实现到头部上。现有测试 `tests/test_mime.py:7-10` 和 `tests/test_service.py:127-158` 只用了 GB2312 字符集内的字，所以测不出这个问题。
- 建议：
  - 头部不要依赖 `policy.default` 的自动解码。可以从 `message.raw_items()` 或 `compat32` 解析拿到原始头部字符串，自己用 `email.header.decode_header` 拆分编码字，再交给 `decode_bytes` 解码。
  - 在 `decode_bytes` 里把 `gb2312`/`gbk`/`x-gbk`/`cp936` 统一当作 `gb18030` 来解码（gb18030 是它们的超集，这也是业界通常的做法）。
  - 遇到 8-bit 原始头部（surrogateescape），用 `.encode("ascii", "surrogateescape")` 还原字节，再按 utf-8 → gb18030 的顺序解码。
  - 附件名也走同一条路径（`get_filename()` 同样受影响）。
- 测试：加入上面三个样例（gb2312 声明的 GBK 字、8-bit GBK 主题、8-bit GBK 附件名），并在 `search_messages` 本地过滤里用 `subject="镕"` 断言能命中。

### B3. 搜索没有工作量上限：本地关键词扫描整个邮箱，摘要还会拉取整封邮件（含附件）

- 位置：`src/inkpost/service.py:150-160`、`src/inkpost/service.py:513-531`、`src/inkpost/service.py:555-565`
- 问题：
  1. 网易账号带 sender/subject 搜索时，`_filter_locally` 会对 `UID SEARCH` 返回的**全部** UID 拉取头部（每 50 个一批）。不带日期条件时就是整个收件箱：一万封邮件是 200 次往返，几乎肯定超过 MCP 客户端的超时。`cursor` 过滤放在本地扫描之后（`service.py:155-156`），翻页也不会减少扫描量。规格要求 “Paginated, hard cap”，现在只给返回条数设了上限，扫描量没有上限。
  2. 每页摘要用 `FULL_ITEMS = BODY.PEEK[]`（`service.py:159`）拉整封原始邮件，只是为了算 `has_attachments`。`limit=100` 时，如果邮件都带大附件，一次调用就可能把几百 MB 读进内存。
- 建议：
  - 摘要改用 `(UID FLAGS RFC822.SIZE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE CONTENT-TYPE)])`，`has_attachments` 从 BODYSTRUCTURE 判断（解析器不想写的话，可以先只看顶层 `multipart/mixed` 加 Content-Type 头做近似判断），不再拉取正文。
  - 本地过滤先应用 `cursor`，再按 UID 从大到小扫描，凑够 `offset+limit` 条就停；同时设一个硬上限（例如每次最多扫 500～1000 个 UID），超出时返回 `scanned`、`scan_truncated: true` 和一个 `next_cursor`，让调用方可以继续翻页。
  - 本地过滤只需要 `HEADER.FIELDS (FROM SUBJECT)`，不需要完整头部。
- 测试：构造 2000 个 UID 的假邮箱，断言一次调用里 `UID FETCH` 涉及的 UID 数不超过上限，并且摘要 FETCH 的 items 里不包含 `BODY.PEEK[]`。

---

## 建议修

### S1. FETCH 解析在 UID 或 FLAGS 出现在 literal 之后时会失败或丢失信息
- 位置：`src/inkpost/imap_proto.py:93-128`、`src/inkpost/imap_proto.py:195-204`
- 问题：literal 之后的内容只有以 `)` 开头时才会并回 meta。实测：`[(b"1 (BODY[] {5}", b"hello"), b" UID 5 FLAGS (\\Seen))"]` 会抛出 `FETCH response did not include UID`，导致 `read_message` 失败；`(b"1 (UID 5 BODY[] {5}", ...), b" FLAGS (\\Seen))"` 能解析，但 flags 丢了。FETCH 响应里各项的顺序由服务器决定，还没在 Coremail（网易）和 QQ 上验证过。
- 建议：把 literal 之后、直到下一个 tuple 或下一个 `\d+ (` 之前的所有 bytes 都拼进 meta，再提取 UID 和 FLAGS。补上对应测试。真实冒烟测试之前最好先修。

### S2. 非 ASCII 搜索把 8-bit UTF-8 放进了 quoted string
- 位置：`src/inkpost/imap_client.py:96-106`
- 问题：RFC 3501 规定 quoted string 只能是 7-bit，8-bit 内容必须用 literal。QQ 账号（`local_keyword_search=false`）用中文 sender/subject 搜索时，服务器可能返回 BAD，或者匹配结果不对。
- 建议：最简单的做法是只要 sender/subject 含非 ASCII，就自动改走本地过滤（这套逻辑已经有了，但要先完成 B3 的扫描上限）。或者用 `imaplib` 的 `literal` 机制，不过 imaplib 一条命令只支持一个 literal。

### S3. 没有 UIDVALIDITY 校验：跨会话的 UID 可能指向别的邮件
- 位置：`src/inkpost/imap_client.py:92-94`、`src/inkpost/service.py:288-322`、`src/inkpost/service.py:400-424`
- 问题：每次工具调用都是新连接。如果在 search 和 `move_to_trash`/`mark_read` 之间邮箱的 UIDVALIDITY 变了（服务器重建索引、文件夹被删了又重建），同一个 UID 可能指向另一封邮件，结果是“误移到垃圾箱”。虽然可以从垃圾箱恢复，但这正是规格里“只影响目标 UID”要防的情况。
- 建议：`select()` 返回 `UIDVALIDITY`（imaplib 的 `response("UIDVALIDITY")`）；search/read 结果里带上 `uidvalidity`；写操作接受一个可选的 `uidvalidity` 参数，不一致就拒绝执行。

### S4. `move_to_trash` 的源文件夹就是垃圾箱时没有拒绝
- 位置：`src/inkpost/service.py:294-307`
- 问题：对垃圾箱本身调用时，MOVE 到同一个文件夹的行为由服务器决定；走 COPY 回退时会先复制出新 UID 的副本，再把原件 EXPUNGE 掉，等于白白改写了 UID。
- 建议：`folder_name == trash` 时直接返回 ValidationError（“已在垃圾箱中，阶段一不提供永久删除”）。

### S5. 头部注入检查只拦 CR/LF/NUL，其他换行类字符会变成 “internal error”
- 位置：`src/inkpost/safety.py:37-43`、`src/inkpost/mimeutil.py:197-205`、`src/inkpost/service.py:335-345`
- 问题：实测 `\x0b`、`\x0c`、`\u2028`、`\x85` 会被 `email` 库以 `ValueError` 拒绝，所以不存在注入，但这个 ValueError 不是 `InkpostError`，最后被 `_guard` 变成 `"internal error"`，调用方不知道错在哪。
- 建议：`reject_header_injection` 改为拒绝 `str.splitlines()` 会当作换行的所有字符（`\r \n \v \f \x1c-\x1e \x85 \u2028 \u2029`）以及 `\x00`。另外在 `build_message` 外层把 `ValueError` 转成 `ValidationError`。

### S6. `read_message` 默认不截断
- 位置：`src/inkpost/service.py:187-202`
- 问题：`max_chars=None` 时整封正文都会返回。几 MB 的 HTML 邮件会撑爆模型上下文，也让 prompt 注入有更大的载荷空间。
- 建议：给一个默认上限（例如 20000），返回 `truncated` 字段。同时设一个最大允许值（目前是 1,000,000，偏大）。

### S7. HTTP 传输可以绑定到非回环地址，而且没有任何鉴权
- 位置：`src/inkpost/cli.py:20`、`src/inkpost/cli.py:44-50`
- 问题：mcp 2.3 只有在 host 是 `127.0.0.1`/`localhost`/`::1` 时才会自动开启 DNS rebinding 防护（`mcpserver/server.py:1164`）。`--host 0.0.0.0` 时防护关闭，又没有 token 鉴权，局域网里任何人都能读信，在 `full` 模式下还能发信。部署本来是阶段三的范围。
- 建议：阶段一对非回环 host 直接报错，或者要求显式加 `--allow-remote` 并打印醒目警告；鉴权放到阶段三做。

### S8. 测试里有几处只是在测 mock 本身
- `tests/test_service.py:101`：`assert "\\Seen" not in fake_imap.flags[...]` 是恒真的，因为 `FakeImap.uid_fetch`（`tests/fakes.py:54-76`）不管用什么 items 都不会设置 `\Seen`。真正起保护作用的是 `validate_fetch_items`。建议让 FakeImap 在非 PEEK 的 fetch 上真的加 `\Seen`，并在 `readonly=True` 时拒绝 STORE/MOVE/EXPUNGE，这样断言才有意义。
- `tests/fakes.py:94-104`：fake 自己重复实现了 MOVE/UIDPLUS 的能力检查。目前的服务层测试同时断言了“没有 COPY”，所以还能测到服务层逻辑；但建议去掉 fake 里的检查，避免以后服务层的检查被删掉时测试还照样通过。
- `tests/test_imap_wire.py:88`：`conn.uid_copy("5", "已删除")` 直接把未编码的中文传给适配器，测试照样通过，说明适配器不检查邮箱名是否已经过 mUTF-7 编码。建议在 `uid_copy`/`uid_move`/`select`/`append`（`src/inkpost/imap_client.py:92-152`）里断言 `mailbox_mutf7.isascii()`，并把这个测试改成传入编码后的名字。
- 缺少的覆盖：SMTP 错误信息的 scrub；`ImaplibConnection.login` 抛出 `imaplib.IMAP4.error` 时的 scrub；search 的 sender/subject 含 CR/LF 时被拒绝；文件夹名含 `"`、`\` 时经过 `quote_imap` 后的完整 SELECT 参数；ID 失败时不继续执行 SELECT；`exc.__cause__ is None`（异常链不带原始异常）。

### S9. 发信和草稿都没有 `Message-ID`
- 位置：`src/inkpost/mimeutil.py:213-225`
- 问题：`EmailMessage` 不会自动生成 `Message-ID`。有些服务器不会补，这会影响反垃圾评分和回复串联。
- 建议：用 `email.utils.make_msgid(domain=<发件地址的域名>)` 生成。

---

## 可以以后再说

- L1. `src/inkpost/imap_proto.py:149-162`：LIST 返回 literal 形式的名字时，会被解析成 `'{4}Test'`（已实测）。`src/inkpost/imap_proto.py:86-89`：只要有一个文件夹名的 mUTF-7 非法，整个 `list_folders` 就会失败，连带 `move_to_trash`/`save_draft` 也找不到角色文件夹。建议跳过非法项或原样保留。
- L2. `src/inkpost/imap_proto.py:131-146`：`parse_search_uids` 只读 `data[0]`，并且遇到任何非数字 token 就报错。服务器分多行返回 SEARCH，或者附带 `(MODSEQ n)` 时会失败。
- L3. `src/inkpost/folders.py:41`：`垃圾箱` 被映射为 junk，但在一些中文客户端里它指的是“回收站”。目前只会影响角色显示，不会导致误移动，可以等真实数据确认后再调整。另外，名字探测只匹配完整名字，`INBOX/Trash` 这种层级名匹配不上。
- L4. `src/inkpost/safety.py:16-23`：`scrub` 只替换原样的密钥。imaplib 发送 LOGIN 时会转义密码里的 `\`、`"`，服务器如果回显的是转义后的形式，就不会被替换。建议同时 scrub 转义后的形式。
- L5. `src/inkpost/server.py:39-48`：`_guard` 吞掉了所有异常却不记任何日志（连异常类型都没有），排障很困难。建议往 stderr 写一条不含消息内容的 `type(exc).__name__` 和调用栈位置。另外，失败结果没有设置 MCP 的 `isError`。
- L6. `src/inkpost/service.py:41-45`：不可信内容只用顶层的 `untrusted` 和 `notice` 字段标注，`body_text` 本身没有边界标记。可以考虑用带随机 nonce 的定界符包住正文。`html_to_text` 也没有丢弃 `display:none` 之类的隐藏文本，这是常见的 prompt 注入载体。
- L7. `src/inkpost/safety.py:110-134`：文件名没有过滤 Unicode 双向控制字符（例如 U+202E），存在 `invoice\u202Efdp.exe` 这类文件名伪装。
- L8. `src/inkpost/safety.py:153-190`：`O_NOFOLLOW` 只保护最后一级路径；中间目录在 resolve 之后被换成符号链接的 TOCTOU 只有本地攻击者能利用，阶段一可以接受。
- L9. `src/inkpost/config.py:114-122`：`password_file` 没有检查文件权限（例如任何人可读的 0644）。可以在权限过宽时给出警告。
- L10. `src/inkpost/config.py:152`：`allowed_dir` 是相对路径时会相对于服务器进程的 CWD 解析，建议要求绝对路径，或相对于配置文件所在目录解析。
- L11. `send_email` 不会把已发送的邮件 APPEND 到“已发送”文件夹。网易和 QQ 的 SMTP 是否自动保存取决于网页端设置，建议在 README 里说明。
- L12. `tests/test_server.py:52,67` 使用了私有属性 `server._tool_manager`，SDK 升级后容易失效。可以改用 `await server.call_tool(...)`。

---

## 逐项核对（规格要求 → 结论）

| 规格项 | 结论 |
|---|---|
| 网易 ID 在 LOGIN 后、SELECT 前发送 | 正确（`service.py:447-451`），测试覆盖了 fake 上的调用顺序和 wire 层的参数引号 |
| 全程 UID 命令 | 正确，wire 测试断言了不存在裸 FETCH/COPY/EXPUNGE |
| modified UTF-7 编解码 | 正确，包括中文、`&-`、emoji |
| move_to_trash：MOVE，或 COPY+STORE+UID EXPUNGE，无 UIDPLUS 时拒绝 | 正确，服务层和适配器两层都有检查；还缺 S3、S4 |
| 读信用 BODY.PEEK，不标已读 | 正确（PEEK + EXAMINE 双重保护）；测试有一处恒真断言（S8） |
| send_email 默认不注册，开启后只允许 full | 正确，测试覆盖了真实的 `list_tools()` |
| 权限模式 | 正确，测试确认被拒绝时不会建立任何连接 |
| RFC2047/gbk 解码 | **头部和附件名不正确（B2）**；正文的回退逻辑正确 |
| 分页上限 | 返回条数有上限，**扫描量和拉取量没有上限（B3）** |
| 凭据不泄露 | 日志、repr、错误信息、异常链都处理了；**TLS 不校验证书（B1）** |
| 附件路径穿越与覆盖 | 正确，测试覆盖了 `../`、绝对路径越界、符号链接、重名加后缀 |
| config.toml/.env/secrets 忽略 | 正确，并且有 `git check-ignore` 测试 |
