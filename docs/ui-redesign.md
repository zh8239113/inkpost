# 控制台 UI 重做规格（2026-12-08，莽哥已批）

## 硬约束
- 只改本 worktree 内文件：`/Users/zhouhang/orca/workspaces/inkpost/ui-redesign-main`。不 push、不 merge、不碰其他目录、不改 git 配置、不装全局包。
- 不读、不建、不改任何 `.env`、`data/`、`config.toml`、密钥文件。
- 不改业务逻辑：`vault.py`、`oauth.py` 的授权/令牌逻辑、`service.py`、`imap_*`、`smtp_*`、`safety.py` 不动（`oauth.py` 只允许为同意页换用共享主题而改渲染调用）。
- CSP 不放宽：仍为 `default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'self'; base-uri 'none'`。因此：不用外链 CSS/JS/字体/图片/CDN；图标只用内联 SVG；不用 `data:` 图片；不引 React/Tailwind/Node 构建；不加新依赖。
- 所有用户输入必须 `esc()` 转义；CSRF 隐藏字段、POST 路由、确认页流程保持不变。
- 每步完成后运行：`/Users/zhouhang/haonan-merge/inkpost-ui/.venv/bin/pytest -q`、`/Users/zhouhang/haonan-merge/inkpost-ui/.venv/bin/ruff check .`、`/Users/zhouhang/haonan-merge/inkpost-ui/.venv/bin/ruff format --check .`，全部通过再继续。基线 116 passed。
- 不加不减功能。允许的新增只有：令牌与 MCP 地址的「复制」按钮（内联 JS，navigator.clipboard，失败时选中文本）；「登录微软」灰按钮改为一行说明文字（不再是按钮）。

## 视觉方向（莽哥偏好）
macOS 风格；毛玻璃背景；左侧栏分组可折叠；中文标签与一眼看懂的短说明；开箱即用；不要花哨变色/渐变按钮/动画。
- 页面底：柔和浅灰蓝背景 + 2–3 块低饱和模糊色斑（纯 CSS radial-gradient）。
- 面板：`background: rgba(255,255,255,.62)` 一类半透明 + `backdrop-filter: blur(20px) saturate(180%)`（带 `-webkit-` 前缀），1px 半透明描边，淡阴影，圆角 12px。
- 字体：`-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", sans-serif`，正文 14–15px。
- 单一强调色（系统蓝 #0a84ff / 深色 #409cff），主按钮实心蓝，次按钮浅灰描边，危险操作红色文字按钮（#d70015 浅色 / #ff6961 深色）。
- 状态徽标：小圆点 + 文字。正常=绿、授权失败=红（整行加 class `is-failed`，保留文字「授权失败」）、未检测=灰。
- 深色模式：`@media (prefers-color-scheme: dark)` 切换一组 CSS 变量，面板改深色半透明。
- 所有颜色、圆角、阴影、间距用 CSS 变量（参考 shadcn/ui 的 token 思路：--background --foreground --card --muted --muted-foreground --border --primary --destructive --radius）。

## 布局
- 登录后页面：左侧固定侧栏（宽约 220px，毛玻璃）+ 右侧内容区（最大宽约 880px）。
- 侧栏顶部：Inkpost 标志（内联 SVG 信封图标）+「邮箱控制台」。
- 侧栏分组（`<details open>` + `<summary>`，可折叠；内联 JS 把各组展开状态存 localStorage `inkpost.nav.<组id>`，页面载入时恢复）：
  - 邮箱：「邮箱账号」`/`、「添加账号」`/accounts/new`
  - 连接 AI：「访问令牌」`/tokens`、「已授权的客户端」`/oauth-clients`（仅当 OAuth 开启时显示该项）
  - 系统：「退出登录」（POST /logout 表单按钮，样式像侧栏链接）
- 当前页在侧栏高亮（浅蓝底 + 蓝字）。
- 窄屏（<= 760px）：侧栏变成顶部条，点「菜单」按钮展开/收起（内联 JS，无 JS 时默认展开也能用）；表格改成堆叠卡片（每行一张卡，字段名作小标签）。
- 每页顶部：标题 + 一句话说明「这页做什么」。
- 未登录页（设置口令、登录）和三个确认页：不带侧栏，居中毛玻璃卡片（宽约 420px），顶部 Inkpost 标志。
  - 确认页带侧栏也可，但须居中卡片布局；危险按钮红色实心，「取消」为次按钮。

## 页面与字段（不加不减）
1. `/setup` 设置管理员口令：设置码、口令（≥8）、再输入一次；说明：设置码在服务启动日志里（docker logs inkpost）。错误提示保留原文。
2. `/login` 登录：管理员口令；说明「这是打开控制台的口令，不是邮箱密码。」。页面须保留 `<h1>登录</h1>`。
3. `/` 邮箱账号：标题「邮箱账号」+ 右上「添加账号」按钮；列表列：邮箱地址（链接到编辑）+ 编号、类型、权限（full 且发信总开关关 → 「可发信（总开关未开）」）、状态徽标、操作（重新测试 POST 按钮、删除链接到确认页）。空态「还没有账号。」+ 添加按钮。flash 提示显示在内容区顶部。
4. `/tokens` 访问令牌（新 GET 页，从原首页拆出）：
   - 说明卡：MCP 地址（`code` + 复制按钮）；一句话说明「在 AI 助手里添加 MCP 服务器，认证选 Bearer token，填下面生成的令牌」；补充「配了 HTTPS 域名就填 https://你的域名/mcp」「只给 MCP 端口做反向代理，不要反代控制台」（这句原文测试要用：须包含「不要反代控制台」）。
   - 生成表单：名称（placeholder 例如：家里的 Grok，提示「只是方便你辨认」）+「生成令牌」。POST /tokens 成功后重定向回 `/tokens`（原来回 `/`）。
   - 一次性展示区（reveal）：显示在 `/tokens` 页顶部，标题「请立刻复制这个令牌」，令牌 `code` + 复制按钮，提示只显示这一次。
   - 列表：名称、开头、创建时间、吊销（链接到确认页）。空态「还没有令牌。」
5. `/oauth-clients` 已授权的客户端（新 GET 页）：说明「通过 OAuth 连接的客户端。吊销后，它的访问令牌和刷新令牌会立刻失效。」；列表：客户端、注册时间、最近使用、吊销。空态原文。OAuth 未开启时该页显示说明「OAuth 未开启」而不是 404 也可（侧栏不显示入口）。吊销成功后回 `/oauth-clients`。
6. `/accounts/new` 添加账号：邮箱类型（下拉 或 macOS 分段控件：126/163/QQ/其他）；「怎么拿授权码」指南改为 `<details>` 折叠块，随类型切换内容（保留四份指南原文与链接）；邮箱地址；授权码（password 输入）；权限三选一（单选卡片，保留三条说明与发信总开关提示）；其他邮箱才显示「高级设置」收发服务器与端口；保存。原「登录微软」按钮改为表单下方一行灰色说明：「微软邮箱（Outlook）登录还没做好，暂时不能添加。」——不要按钮。
7. `/accounts/<id>/edit` 编辑账号：同上，显示「编号 xxx」和说明；授权码留空表示不改（保留原提示）；无 Outlook 说明。
8. 三个确认页（删除账号、吊销令牌、吊销客户端）：保留原标题、原说明文案、「确定删除」/「确定吊销」等原按钮文字与 class `danger`、取消返回链接。取消返回到对应列表页（令牌 → /tokens，客户端 → /oauth-clients，账号 → /）。
9. OAuth 同意页（MCP 端口，`render_oauth_consent`、`render_oauth_return`）：改用共享主题的居中卡片，字段、按钮、文案不变。

## 路由改动（console.py）
- 新增 GET `/tokens` 与 `/oauth-clients`（需登录，同首页鉴权）。
- 令牌生成/吊销、客户端吊销的成功/失败重定向改到对应列表页；flash 与 reveal 机制不变（reveal 显示在 /tokens）。
- 账号的新建/编辑/删除/重新测试仍回 `/`。
- 其他路由与安全逻辑（局域网限制、CSRF、限速、会话）不变。

## 文件
- 新增 `src/inkpost/console_theme.py`：CSS（变量、布局、组件、深色、窄屏）+ 小段 JS（侧栏折叠记忆、窄屏菜单、复制按钮），以及 `page_shell(...)`（带侧栏）与 `card_shell(...)`（居中卡片）两个布局函数。控制台与 OAuth 同意页共用。
- 重写 `src/inkpost/console_pages.py`：拆小函数；新增 `render_tokens`、`render_oauth_clients_page`；`render_home` 只渲染账号。
- 改 `src/inkpost/console.py`：路由与重定向。
- 更新 `tests/test_console.py`（必要时 `tests/test_oauth.py`）：原来断言颜色 `#9f1239` 的改为断言 `is-failed` 与「授权失败」；首页令牌相关断言移到 `/tokens`；新增 `/tokens`、`/oauth-clients` 需登录、CSP 头未变的测试。
