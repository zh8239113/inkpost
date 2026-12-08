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
