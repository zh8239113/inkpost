# Inkpost 控制台 UI 重做审查（Opus）

审查对象：worktree `/Users/zhouhang/orca/workspaces/inkpost/ui-redesign-main`，分支 `ui-redesign`，相对基线 `3715433`（main）的两个提交 `28ffa2b`、`e4e31dc`。改动文件有 `src/inkpost/console_theme.py`（新增）、`console_pages.py`、`console.py`、`cli.py`、`tests/test_console.py` 和 `tests/test_oauth.py`。对照的规格是 `docs/ui-redesign.md`。

这一轮只做了只读审查。除本文件外没有改任何文件，没有 commit，没有连真实邮箱，也没有用真实凭据。

## 怎么测的

- 用 `pytest -q` 跑全部测试：118 passed，比基线 116 多出 2 个新测试。`ruff check .` 和 `ruff format --check .` 都通过。
- 对照基线逐行看了 `git diff 3715433..HEAD`，并把旧版 `console_pages.py` 和新版对照着读，看文案和功能有没有丢。
- 没有起 HTTP 端口。我在 scratchpad 里写了一个脚本，用测试里的 `Client` 直接调用 `ConsoleApp.handle`，数据放在临时目录，跑完已删除。脚本验证了下面这些行为：
  - 令牌名称填 `<img src=x onerror=alert(1)>` 时，`/tokens` 页和吊销确认页都输出转义后的文本，原样字符串不出现。
  - `POST /tokens` 返回 303，跳到 `/tokens`。一次性令牌只显示一次：先访问 `/`，再访问 `/tokens`，仍然显示一次；第二次访问 `/tokens` 就不再显示。
  - 错误的 CSRF 返回 403。`PUT`、`DELETE`、`HEAD /tokens` 都返回 405。
  - OAuth 关闭时，`/oauth-clients` 返回 200，并显示「OAuth 未开启」。
  - 每个登录后的页面都有退出登录表单，当前页在侧栏里带 `aria-current`。
- 看了已有的改后截图 `shots-fix1/01–18`（浅色、深色、窄屏、同意页），以及改前截图 `shots/`。

## 结论摘要

安全面没有退步：
- 用户可控的值都经过 `esc()`。
- CSRF 隐藏字段、POST 路由和确认页流程都没变，侧栏的退出登录也带 CSRF。
- 控制台的 CSP 和基线逐字相同，同意页（MCP 端口，`_frame_headers` 不含 `script-src`）不输出 `<script>`。
- `localStorage` 只存折叠状态 `inkpost.nav.<组>` 的 0 或 1，复制按钮只读 `<code>` 的 `textContent`，不会把内容写进 URL 或日志。
- 新增的 `/tokens`、`/oauth-clients` 走的是和首页相同的鉴权：未设置口令时跳 `/setup`，未登录时跳 `/login`。
- 业务逻辑文件（`vault`、`oauth`、`service` 等）没有改。`cli.py` 两处 `oauth_enabled` 的传参和 MCP 侧判断 OAuth 是否开启的依据一致（都是 `resolve_public_url`）。

视觉上基本达到了规格的要求：
- 整体是 macOS 风格，侧栏分组可以折叠，窄屏时表格变成卡片，深色模式可用，单一强调色，没有渐变按钮和动画。
- 除了令牌区的几句说明，旧功能没有丢。

**必须修 1 条**：复制按钮在局域网 HTTP 下实际复制不了，而且不提示用户（M1）。这正是莽哥在 NAS 上的真实用法。

另外有 7 条建议修，集中在：
- 新手引导被折叠或拆散了（S1、S2、S3）。
- 深色模式下分段控件看不出选中了哪一项（S4）。
- 测试覆盖有缺口（S6）。

---

## 必须修

### M1. 局域网 HTTP 下「复制」按钮不复制，也不告诉用户

- 位置：`src/inkpost/console_theme.py:1035-1062`（复制逻辑），其中 `:1057-1060` 是分支判断。
- 问题：
  - `navigator.clipboard` 只在安全上下文里存在，也就是 HTTPS 或 `localhost`/`127.0.0.1`。控制台按设计只在局域网用 HTTP 打开，规格也写明「不要反代控制台」。莽哥从 Mac 打开 `http://<NAS 局域网 IP>:<端口>` 时，`navigator.clipboard` 是 `undefined`，代码会直接走 `selectText()`。
  - `selectText()` 只把文字选中。按钮文字不变，也没有任何提示。用户点了「复制」，以为已经复制好了，回到 AI 助手粘贴，贴出来的是旧剪贴板内容。
  - 一次性令牌刷新后就看不到了。用户离开页面后只能重新生成令牌，这一步正是新手最容易卡住的地方。
- 改法：
  1. 选中文本之后再试一次 `document.execCommand("copy")`。这个接口在非安全上下文仍然可用，也不需要放宽 CSP。成功就走 `markCopied()`。
  2. 两种方法都失败时，保持文字选中，并把按钮文字改成「已选中，请按 ⌘C 复制」，几秒后恢复成「复制」。
  3. 可以顺手给令牌所在的 `<code>` 加 `user-select: all`，用户单击一下就能全选。
  4. 在 `test_csp_header_unchanged_and_shared_theme_features` 里加断言，确认页面里有 `execCommand` 这个回退分支。

---

## 建议修

### S1. 首页没有指向「访问令牌」的下一步提示

- 位置：`src/inkpost/console_pages.py:237-256`（`render_home`）
- 问题：改版前，首页下半部分就是「连接 AI 助手的令牌」，新用户添加完账号往下一看，就知道下一步做什么。现在令牌拆到了 `/tokens`，首页上没有任何提示。不熟悉的人加完邮箱会停在这里，不知道还要去侧栏的「连接 AI → 访问令牌」生成令牌。
- 改法：在首页说明下面加一行灰字：「加好邮箱后，到 <a href="/tokens">访问令牌</a> 生成令牌，填进 AI 助手。」空态也可以加同样的一句。这只是说明文字，不算新增功能。

### S2. 令牌页丢了「注意这是 MCP 的端口，不是控制台的端口」等说明

- 位置：`src/inkpost/console_pages.py:305-314`；旧版在 `console_pages.py@3715433:271-275`。
- 问题：
  - 旧版有「（例如 Grok）」「注意这是 MCP 的端口，不是控制台的端口」「完整令牌只显示一次」这三句，新版都删了。
  - 控制台和 MCP 是两个端口，莽哥最容易把控制台的地址填进 AI 助手，这句提醒有实际作用。
  - 「完整令牌只显示一次」现在要等生成之后才看得到，用户生成之前不知道。
  - `:311` 写的是「填下面生成的令牌」，但令牌生成后显示在页面顶部，「下面」的方向是错的。
- 改法：把 `:311` 改成：「在 AI 助手（例如 Grok）里添加 MCP 服务器，地址填上面这个（注意是 MCP 的端口，不是控制台的端口），认证选 Bearer token，填你生成的令牌。」并在「生成令牌」按钮旁边的提示里补一句「完整令牌只显示一次」。

### S3. 添加账号时「怎么拿授权码」默认是折叠的

- 位置：`src/inkpost/console_pages.py:559-571`（`_guide`），`:568` 输出的 `<details>` 没有 `open`。
- 问题：拿授权码是整个流程里最关键、也最容易做错的一步，上一轮审查的 B1 就是在讲这一步。现在它被折成一行蓝字，见截图 06 和 13，新手很可能直接跳过，然后在「授权码」一栏填网页登录密码。
- 改法：在添加账号页（`editing=False`）给当前选中服务商的指南加 `open`，编辑页保持折叠。`_guide` 加一个 `opened: bool` 参数就能做到。

### S4. 深色模式下分段控件看不出选中了哪一项

- 位置：`src/inkpost/console_theme.py:494-498`（`.seg-option input:checked + span`）；深色下的 `--card-solid` 定义在 `:84`。
- 问题：深色下选中项的底色是 `rgba(38,43,54,.86)`，和控件底色几乎一样（截图 13 里的「126 邮箱」）。用户看不出自己选的是哪种邮箱。
- 改法：在深色变量里给选中项单独定义一个更亮的底色，比如 `--segment-active: rgba(255,255,255,.14)`。或者把选中项改成 `--primary-soft` 底色加 `--primary` 字色。浅色模式可以保持现状。

### S5. 首页表格「操作」表头和内容没有对齐

- 位置：`src/inkpost/console_theme.py:721-723`（`th` 左对齐）和 `:752-755`（`td.actions` 右对齐）。
- 问题：截图 02 和 12 里，「操作」表头在左边，下面的「重新测试 / 删除」在右边，看起来像是错位了。令牌页、客户端页的「吊销」也是同样的情况。
- 改法：给最后一列表头加 `text-align: right`，例如 `th:last-child { text-align: right; }`。也可以把 `td.actions` 改成左对齐。

### S6. 测试没有锁住几处新行为

- 位置：`tests/test_console.py`、`tests/test_oauth.py:398-405`
- 缺口：
  1. 令牌吊销和客户端吊销跳转到哪里：现有测试只 `follow` 之后检查 flash 文案，没断言 `Location` 是 `/tokens` 和 `/oauth-clients`。
  2. `/tokens` 页上令牌名称的转义：`test_console.py` 里没有用带 `<` 的名称测过。客户端名称的转义在 `test_oauth.py` 里有。
  3. `cli.py` 往 `ConsoleApp` 传 `oauth_enabled` 这一步没有测试：`resolve_public_url` 返回空时应该是 False，有值时应该是 True。
  4. M1 修好后，复制回退分支也要有断言。
- 改法：给以上几处各补一两行断言。第 3 条可以用 monkeypatch 替换 `ConsoleApp`，捕获构造参数。

### S7. `render_home` 留着已经用不到的参数

- 位置：`src/inkpost/console_pages.py:212-224`
- 问题：`tokens`、`reveal`、`mcp_url`、`oauth_clients` 这四个参数收进来后马上 `del` 掉，是兼容旧签名留下的。以后有人往这几个参数传值，会以为首页还会显示这些内容。
- 改法：删掉这四个参数和那行 `del`。调用方 `console.py:_home` 已经不传它们了。

---

## 可不改

### N1. 一次性令牌只在访问 `/tokens` 时才清掉

- 位置：`src/inkpost/console.py:351-356`
- 说明：改版前访问 `/` 也会清掉 `session.reveal`，现在只有 `/tokens` 会清。实测生成后先去 `/`，再去 `/tokens`，令牌仍然显示一次，之后就不再显示。因为生成后总会 303 到 `/tokens`，令牌不会被多看一次，安全上没有影响。如果想更保守，可以在 `_home` 里也清掉 `session.reveal`。

### N2. OAuth 关闭时，已有的客户端在侧栏里找不到

- 位置：`src/inkpost/console_theme.py:1087-1092`，`src/inkpost/console_pages.py:343`
- 说明：如果以前开过 OAuth，后来去掉了 `public_url`，侧栏就不再显示「已授权的客户端」。不过直接访问 `/oauth-clients` 仍能看到并吊销这些客户端，这些客户端的令牌在 OAuth 关闭时本来也不会被接受。这符合规格。如果想更周到，可以在「有客户端」时也显示入口。
- 同一种情况下，`/oauth-clients` 页在侧栏里没有高亮项，只是外观问题。

### N3. `_oauth_is_enabled` 的推断逻辑只在测试或嵌入时用到

- 位置：`src/inkpost/console.py:334-337`
- 说明：只有 `oauth_enabled is None` 时，才按「存在客户端或存在 `oauth.json`」来推断。`cli.py` 的两条启动路径都会显式传入参数，所以生产环境不会走推断。可以在 docstring 里写一句「仅用于未显式传参的场景」。

### N4. 时间显示成 UTC 的 ISO 格式

- 位置：`src/inkpost/console_pages.py:650`、`:661-662`
- 说明：页面显示的是 `2026-12-08T04:17:37Z` 这样的 UTC 时间，莽哥要自己加 8 小时。改版前也是这样，不算这次引入的问题。以后可以在渲染层格式化成本地时间，比如「12-08 12:17」，不涉及业务逻辑。

### N5. 毛玻璃效果几乎看不出来

- 位置：`src/inkpost/console_theme.py:143-152`（背景色斑），`--card` 定义在 `:34`。
- 说明：背景色斑的饱和度很低，面板的不透明度接近 0.64 到 0.82，截图里看起来就是普通的白卡片。这符合「不要花哨」，也符合规格的数值。如果莽哥想要更明显的 macOS 质感，可以把 `--blob-*` 的 alpha 提高 0.1 左右。

### N6. 同意页的品牌副标题写的是「邮箱控制台」

- 位置：`src/inkpost/console_pages.py:184-189`，副标题来自 `_brand_html`。
- 说明：同意页是在 MCP 端口上打开的，品牌下面仍写「邮箱控制台」，可能让人以为自己打开的是控制台。可以给 `card_shell` 传一个副标题参数，同意页显示「授权」或者不显示副标题。

### N7. 控制台 CSP 里没有 `frame-ancestors`

- 位置：`src/inkpost/console.py:763-767`
- 说明：这是改版前就有的情况，这次没有放宽，规格也要求 CSP 保持不变。控制台只在局域网使用，风险很低。以后如果要加固，可以补上 `frame-ancestors 'none'` 和 `X-Frame-Options: DENY`，这需要莽哥另外批准。

### N8. 窄屏刚打开时，菜单会先展开一下再收起

- 位置：`src/inkpost/console_theme.py:1021-1032`
- 说明：`<script>` 放在 body 末尾，窄屏下页面先以展开状态渲染，脚本执行后才折叠，可能闪一下。好处是没有 JS 时菜单默认展开，仍然能用，这符合规格。可以不改。

---

## 复审（861a85d）

复审对象：同一个 worktree 的提交 `861a85d`，和上一轮审查时的 `e4e31dc` 对比。本轮改了 `console.py`、`console_pages.py`、`console_theme.py`，测试改了 `test_cli.py`、`test_console.py`、`test_oauth.py`、`test_vault_mail.py`。

怎么测的：
- 逐行读了 `git diff e4e31dc..861a85d`。
- 用 `pytest -q` 跑全部测试：119 passed。`ruff check .` 和 `ruff format --check .` 都通过。
- 看了 `shots-final/` 里 01–18 的截图。

除了本节，这一轮没有改任何文件，也没有提交。

结论：M1 和 S1–S7 都已经解决。这轮改动没有引入新的安全或正确性问题。**必须修 0 条**，另有 2 条很小的建议修。

### 1. M1、S1–S7 的落实情况

| 条目 | 结论 | 依据 |
|---|---|---|
| M1 复制兜底 | 已解决 | `console_theme.py:1077-1117`：剪贴板接口不可用或被拒绝时，先用隐藏 textarea 加 `execCommand("copy")` 复制，失败再选中 `<code>` 里的文字重试。两次都失败时，文字保持选中，按钮显示「已选中，请按 ⌘C / Ctrl+C」4 秒。令牌文字也加了 `user-select: all`。测试锁住了 `execCommand("copy")` 和提示文案。 |
| S1 首页下一步提示 | 已解决 | `console_pages.py:257` 在页头加了一行，空态 `:241` 也有同一句，截图 02 和 15 里都能看到。 |
| S2 令牌页说明 | 已解决 | `:316-317` 补回「（例如 Grok）」「注意是 MCP 的端口，不是控制台的端口」，「下面」改成了「上面这个」和「你生成的」。生成表单的提示补了「完整令牌只显示一次」。 |
| S3 授权码指南默认展开 | 已解决 | `_guide(..., opened=not editing)`：添加页默认展开，编辑页保持折叠。两种情况都有测试，截图 13 能看到。 |
| S4 深色模式分段控件 | 已解决 | 新增 `--segment-active` 和 `--segment-active-border`，选中项加粗并带内描边。截图 13 的深色模式下，「126 邮箱」能明显看出是选中的。 |
| S5 「操作」列对齐 | 已解决 | 加了 `th:last-child { text-align: right }`，截图 02 和 03 里表头和按钮对齐了。 |
| S6 测试缺口 | 已解决 | 令牌生成和吊销都断言了 303 跳转和 `Location: /tokens`。令牌名称用 `<img …>` 测了 `/tokens` 页和确认页的转义。客户端吊销断言了跳转到 `/oauth-clients`。`test_cli.py` 测了 `oauth_enabled` 随 `INKPOST_PUBLIC_URL` 变化，取值依次是 False 和 True。复制兜底分支也有断言。 |
| S7 去掉多余参数 | 已解决 | `render_home` 删掉了 4 个参数和那行 `del`。`test_vault_mail.py` 的调用同步改了，另有签名断言防止加回来。 |

N4、N5、N6、N8 也都做了：
- N4：时间在浏览器里转成本地时间显示。
- N5：背景色斑加深，面板更透明。
- N6：同意页的副标题改成「邮箱 MCP 授权」。
- N8：在 `<head>` 里先给 `html` 加上 `js` class，窄屏不再闪一下。

### 2. 新改动的安全和正确性

- **`_clock` 改成输出 ISO UTC**（`console.py:801-804`）：
  - 改动只影响已授权客户端列表的「注册时间」和「最近使用」两列，吊销确认页的文案里没用到时间。
  - `datetime.UTC` 需要 Python 3.11 及以上，和 `pyproject` 里的 `requires-python >=3.11` 一致。
  - 值为空时仍返回「还没有」，`_time_tag` 不会把它当成时间，按原样转义输出。
  - 没有 JS 时显示的是 UTC 原文，能接受。
- **`<time>` 标签和本地化 JS**：
  - `_time_tag`（`console_pages.py:651`）里，`datetime` 属性和标签内文字都经过 `esc()`。
  - JS（`console_theme.py:1129`）读取属性后 `new Date()` 解析，结果写进 `textContent`，原文写进 `title`，都不是 HTML 写入，不能注入。
  - 解析失败时保持原文。
- **`html.js` 首帧脚本**：
  - 这段脚本（`console_theme.py:1230`）只在 `page_shell` 里，内容是固定字符串，CSP 的 `script-src 'unsafe-inline'` 本来就允许。
  - 窄屏菜单的隐藏规则写在 `@media (max-width: 760px)` 里面（`:927`），桌面不受影响。
  - 没有 JS 时 `html` 上没有 `js` class，菜单默认展开，仍然能用。
- **`execCommand` 复制兜底**：
  - 只复制 `<code>` 的 `textContent`，用到的临时 textarea 在 `finally` 里移除。
  - 不访问网络，不写 URL、`localStorage` 或控制台日志，令牌不会泄露到别处。
- **首页新加的 `/tokens` 链接**：两处都是写死的字符串，没有用户输入，不需要转义。
- **OAuth 同意页**：
  - `render_oauth_consent` 和 `render_oauth_return` 仍然传 `include_script=False`。
  - `card_shell` 不输出 `html.js` 脚本，因为那段只在 `page_shell` 里。
  - 测试断言了两个页面都不含 `<script`，MCP 端口的 CSP 没有改。
- 控制台的 CSP、CSRF、路由和鉴权都没有变化，业务逻辑文件也没有改。

### 3. 截图易用性（shots-final）

- 首页（02）的下一步提示一眼能看到，「访问令牌」是蓝色链接；「操作」列已经对齐。
- 令牌页（03、16）显示的是本地时间，比如「2026-12-07 20:29」，比 UTC 好懂，端口提醒也回来了。
- 添加账号页（13，深色）的指南默认展开，选中的邮箱类型清楚，整体信息密度合适。
- 窄屏（14、15、16）：菜单默认收起，展开后分组清晰，表格变成了卡片，没有横向滚动。
- 同意页（18）的副标题是「邮箱 MCP 授权」，不会再被当成控制台。
- 毛玻璃色斑比上一轮明显一些，仍然克制，符合「不花哨」。

### 必须修

无。

### 建议修

#### R1. 令牌页说明里括号前多了一个空格

- 位置：`src/inkpost/console_pages.py:316-317`
- 问题：源码在「上面这个」后面换行，HTML 把换行渲染成空格，截图 03 和 16 里显示成「地址填上面这个 （注意是…」，中文全角括号前多了一个空格。
- 改法：在全角括号之前或之后换行，不要让换行落在括号前面。或者把这一句写在同一行。

#### R2. 没有账号时，「加好邮箱后…」会出现两次

- 位置：`src/inkpost/console_pages.py:241`（空态）和 `:257`（页头）
- 问题：没有账号时，页头和空态卡片里会出现两句一模一样的话，略显重复。
- 改法：两种做法任选其一：
  - 页头那一句只在有账号时输出。
  - 去掉空态里的那一句，空态只保留「还没有账号。」和「添加账号」按钮。
