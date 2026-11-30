"""Server-rendered pages for the account console. No frontend build."""

from __future__ import annotations

import html

from inkpost.vault import AccountRecord, TokenInfo

_GUIDES: tuple[dict[str, str], ...] = (
    {
        "id": "126",
        "title": "126 邮箱怎么获取授权码",
        "href": "https://mail.126.com/",
        "link": "打开 126 邮箱",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.126.com/' target='_blank' "
            "rel='noopener noreferrer'>mail.126.com</a>。</li>"
            "<li>进入「设置」→「POP3/SMTP/IMAP」。</li>"
            "<li>开启 IMAP/SMTP 服务。</li>"
            "<li>按页面提示用短信设置<strong>客户端授权码</strong>。"
            "把这串授权码填到下面的「授权码」一栏，不是网页登录密码。</li>"
            "</ol>"
        ),
    },
    {
        "id": "163",
        "title": "163 邮箱怎么获取授权码",
        "href": "https://mail.163.com/",
        "link": "打开 163 邮箱",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.163.com/' target='_blank' "
            "rel='noopener noreferrer'>mail.163.com</a>。</li>"
            "<li>进入「设置」→「POP3/SMTP/IMAP」，开启 IMAP/SMTP。</li>"
            "<li>按页面提示用短信设置<strong>客户端授权码</strong>。"
            "把这串授权码填到下面的「授权码」一栏，不是网页登录密码。</li>"
            "</ol>"
        ),
    },
    {
        "id": "qq",
        "title": "QQ 邮箱怎么获取授权码",
        "href": "https://mail.qq.com/",
        "link": "打开 QQ 邮箱",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.qq.com/' target='_blank' "
            "rel='noopener noreferrer'>mail.qq.com</a>。</li>"
            "<li>进入「设置」→「账号与安全」，开启 IMAP/SMTP。</li>"
            "<li>用短信生成授权码。"
            "<a href='https://service.mail.qq.com/detail/0/75' "
            "target='_blank' rel='noopener noreferrer'>查看 QQ 邮箱说明</a>。</li>"
            "<li>把生成的授权码填到下面的「授权码」一栏，不是 QQ 密码。</li>"
            "</ol>"
        ),
    },
    {
        "id": "custom",
        "title": "其他邮箱",
        "href": "",
        "link": "",
        "body": (
            "<p>向邮箱服务商要客户端授权码或专用密码，不是网页登录密码。"
            "收信、发信服务器填在下方「高级设置」里，端口一般是 993 和 465。</p>"
        ),
    },
)

_PROVIDERS = (
    ("126", "126 邮箱"),
    ("163", "163 邮箱"),
    ("qq", "QQ 邮箱"),
    ("custom", "其他邮箱"),
)
_MODES = (
    ("readonly", "只读", "只能搜索、阅读"),
    ("draft", "可存草稿", "还能标记、移到垃圾箱、存草稿，不能发信"),
    ("full", "可发信", "在可存草稿之外，还可以发信"),
)
_PLACEHOLDERS = {
    "126": "yourname@126.com",
    "163": "yourname@163.com",
    "qq": "yourname@qq.com",
    "custom": "name@example.com",
}
_MODE_LABEL = {value: label for value, label, _hint in _MODES}
_PROVIDER_LABEL = dict(_PROVIDERS)


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def render_login(*, csrf: str, error: str | None) -> str:
    return _layout(
        "登录",
        f"""
        <h1>登录</h1>
        {_error(error)}
        <form method="post" action="/login" autocomplete="off">
          {_csrf(csrf)}
          <label>管理员口令
            <input type="password" name="password" required autocomplete="current-password">
          </label>
          <p class="hint">这是打开控制台的口令，不是邮箱密码。</p>
          <button type="submit">登录</button>
        </form>
        """,
    )


def render_setup(*, csrf: str, error: str | None) -> str:
    return _layout(
        "设置口令",
        f"""
        <h1>设置管理员口令</h1>
        <p class="hint">口令至少 8 位。只保存加密后的结果，页面上不会再显示。</p>
        <p class="hint">一次性设置码打印在启动控制台的终端里，不会出现在本页。</p>
        {_error(error)}
        <form method="post" action="/setup" autocomplete="off">
          {_csrf(csrf)}
          <label>设置码
            <input name="setup_code" required autocomplete="off" spellcheck="false">
          </label>
          <p class="hint">把终端里那一串设置码填在这里。</p>
          <label>口令
            <input type="password" name="password" required minlength="8"
              autocomplete="new-password">
          </label>
          <label>再输入一次
            <input type="password" name="confirm" required minlength="8"
              autocomplete="new-password">
          </label>
          <button type="submit">保存并进入</button>
        </form>
        """,
    )


def render_oauth_consent(
    *,
    csrf: str = "",
    txn: str = "",
    client_name: str = "",
    redirect_uri: str = "",
    needs_password: bool = False,
    error: str | None = None,
) -> str:
    """Consent page served on the MCP port. Names and redirect URIs are escaped."""
    problem = f"<p class='error'>{esc(error)}</p>" if error else ""
    if not txn:
        body = problem or "<p>没有可以确认的授权请求。</p>"
    elif not needs_password:
        body = f"""
        {problem}
        <p>客户端 <strong>{esc(client_name)}</strong></p>
        <p>回调地址 <code>{esc(redirect_uri)}</code></p>
        <p>请先在控制台设置管理员口令，再回到这里同意授权。</p>
        <form method="post" action="/oauth/consent">
          <input type="hidden" name="csrf" value="{esc(csrf)}">
          <input type="hidden" name="txn" value="{esc(txn)}">
          <button type="submit" name="decision" value="deny">拒绝</button>
        </form>
        """
    else:
        body = f"""
        {problem}
        <p>客户端 <strong>{esc(client_name)}</strong> 想访问这台 Inkpost 的邮箱工具。</p>
        <p>回调地址 <code>{esc(redirect_uri)}</code></p>
        <form method="post" action="/oauth/consent">
          <input type="hidden" name="csrf" value="{esc(csrf)}">
          <input type="hidden" name="txn" value="{esc(txn)}">
          <label>管理员口令
            <input type="password" name="password" autocomplete="current-password">
          </label>
          <button type="submit" name="decision" value="allow">同意授权</button>
          <button type="submit" name="decision" value="deny">拒绝</button>
        </form>
        """
    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>授权 · Inkpost</title>
<style>
body {{
  margin: 0; background: #f4f0e8; color: #1c1917;
  font: 16px/1.5 "PingFang SC", "Noto Sans SC", sans-serif;
}}
main {{ width: min(640px, calc(100% - 32px)); margin: 32px auto; }}
form {{ background: #fffdf8; border: 1px solid #e6dfd2; border-radius: 12px; padding: 16px; }}
label {{ display: block; margin: 12px 0; }}
input {{
  display: block; width: 100%; margin-top: 4px; padding: 8px 10px;
  border: 1px solid #d6d0c4; border-radius: 8px; font: inherit;
}}
button {{
  background: #7c2d12; color: #fffdf8; border: 0; border-radius: 8px;
  padding: 8px 14px; font: inherit; cursor: pointer; margin-right: 8px;
}}
code {{ word-break: break-all; }}
.error {{ background: #fde8e6; color: #9f1239; padding: 8px 10px; border-radius: 8px; }}
</style>
</head>
<body><main><h1>授权访问</h1>{body}</main></body>
</html>
"""


def render_oauth_return(*, redirect_uri: str) -> str:
    """200 page that navigates to the client. A form 302 is blocked by CSP in Chrome."""
    href = esc(redirect_uri)
    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="refresh" content="0;url={href}">
<title>返回客户端 · Inkpost</title>
</head>
<body>
<main>
<p>正在返回客户端。</p>
<p>如果没有自动跳转，请点下面的链接。</p>
<p><a href="{href}">返回客户端</a></p>
</main>
</body>
</html>
"""


def render_home(
    *,
    csrf: str,
    accounts: tuple[AccountRecord, ...],
    tokens: tuple[TokenInfo, ...],
    flashes: list[tuple],
    reveal: str | None,
    mcp_url: str,
    send_email: bool,
    oauth_clients: tuple[tuple[str, str, str, str], ...] = (),
) -> str:
    rows = "\n".join(_account_row(item, csrf, send_email=send_email) for item in accounts) or (
        "<tr><td colspan='5' class='hint'>还没有账号。</td></tr>"
    )
    token_rows = "\n".join(_token_row(item) for item in tokens) or (
        "<tr><td colspan='4' class='hint'>还没有令牌。</td></tr>"
    )
    return _layout(
        "控制台",
        f"""
        {_toolbar(csrf)}
        {_flashes(flashes)}
        {_reveal(reveal, mcp_url)}
        <section>
          <div class="row">
            <h1>邮箱账号</h1>
            <a class="button" href="/accounts/new">添加账号</a>
          </div>
          <table>
            <thead><tr><th>邮箱地址</th><th>类型</th><th>权限</th><th>状态</th><th></th></tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        <section>
          <h2>连接 AI 助手的令牌</h2>
          <p class="hint">在 AI 助手（例如 Grok）里添加 MCP 服务器。地址填
          <code>{esc(mcp_url)}</code>，注意这是 MCP 的端口，不是控制台的端口。
          如果给 MCP 配了 HTTPS 域名，就填 <code>https://你的域名/mcp</code>。
          认证方式选 Bearer token，填下面生成的令牌。完整令牌只显示一次。
          不再使用时，点「吊销」并确认。只给 MCP 端口做反向代理，不要反代控制台。</p>
          <form method="post" action="/tokens">
            {_csrf(csrf)}
            <label>名称
              <input name="label" maxlength="40" placeholder="例如：家里的 Grok">
            </label>
            <p class="hint">只是方便你辨认，例如这台手机或这个机器人。</p>
            <button type="submit">生成令牌</button>
          </form>
          <table>
            <thead><tr><th>名称</th><th>开头</th><th>创建时间</th><th></th></tr></thead>
            <tbody>{token_rows}</tbody>
          </table>
        </section>
        {_oauth_clients(oauth_clients)}
        """,
    )


def render_account_form(
    *,
    csrf: str,
    editing: bool,
    error: str | None,
    detail: str | None = None,
    send_email: bool = True,
    provider: str,
    account_id: str,
    address: str,
    mode: str,
    imap_host: str,
    imap_port: str,
    smtp_host: str,
    smtp_port: str,
) -> str:
    action = f"/accounts/{esc(account_id)}" if editing else "/accounts"
    title = "编辑账号" if editing else "添加账号"
    number = (
        f"<p>编号 <code>{esc(account_id)}</code></p>"
        "<p class='hint'>编号是自动生成的。调用工具时也可以直接填完整邮箱地址。</p>"
        if editing
        else ""
    )
    code_hint = (
        "留空表示不修改。页面不会显示已经保存的授权码。"
        if editing
        else "收信和发信都验证成功后才会保存。"
    )
    required = "" if editing else " required"
    options = "\n".join(
        f"<option value='{value}'{' selected' if value == provider else ''}>{esc(label)}</option>"
        for value, label in _PROVIDERS
    )
    mode_bits: list[str] = []
    for value, label, hint in _MODES:
        if value == "full" and not send_email:
            hint = (
                "在可存草稿之外，还可以发信。现在发信功能未开启，选了也发不出去。"
                "要发信，需要在配置文件里设置 [features] send_email = true 后重启。"
            )
        mode_bits.append(_mode_choice(value, label, hint, mode))
    modes = "\n".join(mode_bits)
    guides = "\n".join(_guide(item, provider) for item in _GUIDES)
    advanced_hidden = "" if provider == "custom" else " hidden"
    placeholder = _PLACEHOLDERS.get(provider, "name@example.com")
    outlook = "" if editing else _outlook()
    return _layout(
        title,
        f"""
        {_toolbar(csrf)}
        {outlook}
        <h1>{title}</h1>
        {_error(error, detail)}
        <form method="post" action="{action}" autocomplete="off">
          {_csrf(csrf)}
          {number}
          <label>邮箱类型
            <select name="provider" id="provider">{options}</select>
          </label>
          <p class="hint">选择邮箱服务商。126、163、QQ 的服务器不用自己填。</p>
          {guides}
          <label>邮箱地址
            <input id="address" name="address" type="email" required
              value="{esc(address)}" placeholder="{esc(placeholder)}" autocomplete="off">
          </label>
          <p class="hint">用来登录这个邮箱的完整地址，例如 yourname@126.com。</p>
          <label>授权码
            <input type="password" name="authorization_code" autocomplete="off"
              spellcheck="false"{required}>
          </label>
          <p class="hint">不是登录密码。{code_hint}</p>
          <fieldset>
            <legend>权限</legend>
            {modes}
          </fieldset>
          <div id="advanced"{advanced_hidden}>
            <h2>高级设置</h2>
            <p class="hint">126、163、QQ 的服务器已经内置，不用填。
            只有选「其他邮箱」时才需要填写。</p>
            <label>收信服务器
              <input name="imap_host" value="{esc(imap_host)}" placeholder="imap.example.com">
            </label>
            <p class="hint">收信服务器的主机名。其他邮箱常用 993 端口。</p>
            <label>收信端口
              <input name="imap_port" value="{esc(imap_port)}" inputmode="numeric">
            </label>
            <p class="hint">填 1 到 65535 的数字。</p>
            <label>发信服务器
              <input name="smtp_host" value="{esc(smtp_host)}" placeholder="smtp.example.com">
            </label>
            <p class="hint">发信服务器的主机名。其他邮箱常用 465 端口。</p>
            <label>发信端口
              <input name="smtp_port" value="{esc(smtp_port)}" inputmode="numeric">
            </label>
          </div>
          <button type="submit">保存</button>
        </form>
        <script>
        (function () {{
          var select = document.getElementById("provider");
          var address = document.getElementById("address");
          var advanced = document.getElementById("advanced");
          var examples = {{
            "126": "yourname@126.com",
            "163": "yourname@163.com",
            "qq": "yourname@qq.com",
            "custom": "name@example.com"
          }};
          if (!select) return;
          function sync() {{
            var value = select.value;
            document.querySelectorAll("[data-guide]").forEach(function (node) {{
              node.hidden = node.getAttribute("data-guide") !== value;
            }});
            if (address && examples[value]) address.placeholder = examples[value];
            if (advanced) advanced.hidden = value !== "custom";
          }}
          select.addEventListener("change", sync);
          sync();
        }})();
        </script>
        """,
    )


def _mode_choice(value: str, label: str, hint: str, selected: str) -> str:
    checked = " checked" if value == selected else ""
    return (
        f"<label class='choice'><input type='radio' name='mode' value='{value}'{checked}>"
        f"<span>{esc(label)}</span><small>{esc(hint)}</small></label>"
    )


def _outlook() -> str:
    return """
    <section class="outlook">
      <button type="button" disabled>登录微软</button>
      <p class="hint">微软邮箱登录还没做好，点这个按钮不会连接微软。</p>
    </section>
    """


def _guide(item: dict[str, str], selected: str) -> str:
    hidden = "" if item["id"] == selected else " hidden"
    link = ""
    if item["href"]:
        link = (
            f"<p><a href='{esc(item['href'])}' target='_blank' "
            f"rel='noopener noreferrer'>{esc(item['link'])}</a></p>"
        )
    return (
        f"<section class='guide' data-guide='{esc(item['id'])}'{hidden}>"
        f"<h2>{esc(item['title'])}</h2>{link}{item['body']}</section>"
    )


def _account_row(item: AccountRecord, csrf: str, *, send_email: bool) -> str:
    failed = item.status == "auth_failed"
    row_class = " class='is-failed'" if failed else ""
    if failed:
        status = "<span class='is-failed'>授权失败</span>"
    elif item.status == "ok":
        status = "正常"
    else:
        status = "未检测"
    retest = (
        f"<form method='post' action='/accounts/{esc(item.id)}/retest' class='inline'>"
        f"{_csrf(csrf)}<button type='submit'>重新测试</button></form>"
    )
    delete = f"<a class='danger' href='/accounts/{esc(item.id)}/delete'>删除</a>"
    kind = _PROVIDER_LABEL.get(item.provider, item.provider)
    permission = _MODE_LABEL.get(item.mode, item.mode)
    if item.mode == "full" and not send_email:
        permission = "可发信（总开关未开）"
    return (
        f"<tr{row_class}>"
        f"<td><a href='/accounts/{esc(item.id)}/edit'>{esc(item.address)}</a>"
        f"<div class='hint'>编号 {esc(item.id)}</div></td>"
        f"<td>{esc(kind)}</td><td>{esc(permission)}</td>"
        f"<td>{status}</td><td class='actions'>{retest}{delete}</td></tr>"
    )


def _token_row(item: TokenInfo) -> str:
    revoke = f"<a class='danger' href='/tokens/{esc(item.id)}/revoke'>吊销</a>"
    return (
        f"<tr><td>{esc(item.label)}</td><td><code>{esc(item.prefix)}…</code></td>"
        f"<td>{esc(item.created)}</td><td>{revoke}</td></tr>"
    )


def _reveal(token: str | None, mcp_url: str) -> str:
    if not token:
        return ""
    return (
        "<section class='reveal'><h2>请立刻复制这个令牌</h2>"
        f"<p>MCP 地址：<code>{esc(mcp_url)}</code></p>"
        "<p>如果给 MCP 配了 HTTPS 域名，地址用 <code>https://你的域名/mcp</code>。</p>"
        "<p>只显示这一次。刷新或离开后不能再查看。把它填进 AI 助手的 Bearer token。</p>"
        f"<code>{esc(token)}</code></section>"
    )


def _flashes(items: list[tuple]) -> str:
    blocks: list[str] = []
    for item in items:
        kind, text = item[0], item[1]
        detail = item[2] if len(item) > 2 else None
        blocks.append(f"<p class='flash {esc(kind)}' role='status'>{esc(text)}</p>")
        blocks.append(_detail(detail))
    return "".join(blocks)


def _error(message: str | None, detail: str | None = None) -> str:
    if not message:
        return ""
    return f"<p class='error' role='alert'>{esc(message)}</p>{_detail(detail)}"


def _detail(detail: str | None) -> str:
    if not detail:
        return ""
    return f"<details class='tech'><summary>技术详情</summary><pre>{esc(detail)}</pre></details>"


def render_confirm(
    *,
    csrf: str,
    title: str,
    message: str,
    action: str,
    confirm_label: str,
) -> str:
    return _layout(
        title,
        f"""
        {_toolbar(csrf)}
        <h1>{esc(title)}</h1>
        <p>{esc(message)}</p>
        <form method="post" action="{esc(action)}">
          {_csrf(csrf)}
          <button class="danger" type="submit">{esc(confirm_label)}</button>
          <a class="button quiet" href="/">取消</a>
        </form>
        """,
    )


def _csrf(token: str) -> str:
    return f"<input type='hidden' name='csrf' value='{esc(token)}'>"


def _oauth_clients(clients: tuple[tuple[str, str, str, str], ...]) -> str:
    if clients:
        rows = "\n".join(
            "<tr>"
            f"<td>{esc(name)}</td><td>{esc(registered)}</td><td>{esc(used)}</td>"
            f"<td><a class='danger' href='/oauth-clients/{esc(client_id)}/revoke'>吊销</a></td>"
            "</tr>"
            for client_id, name, registered, used in clients
        )
    else:
        rows = "<tr><td colspan='4' class='hint'>还没有通过 OAuth 授权的客户端。</td></tr>"
    return f"""
        <section>
          <h2>已授权的客户端</h2>
          <p class="hint">通过 OAuth 连接的客户端。吊销后，它的访问令牌和刷新令牌会立刻失效。</p>
          <table>
            <thead><tr><th>客户端</th><th>注册时间</th><th>最近使用</th><th></th></tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
    """


def _toolbar(csrf: str) -> str:
    return (
        "<nav><a href='/'>邮箱账号</a>"
        f"<form method='post' action='/logout' class='inline'>{_csrf(csrf)}"
        "<button type='submit'>退出</button></form></nav>"
    )


def _layout(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{esc(title)} · Inkpost</title>
<style>
:root {{ color-scheme: light; }}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; background: #f4f0e8; color: #1c1917;
  font: 16px/1.5 "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Segoe UI", sans-serif;
}}
header, main {{ width: min(960px, calc(100% - 32px)); margin: 0 auto; }}
header {{
  display: flex; justify-content: space-between;
  align-items: baseline; padding: 24px 0 8px;
}}
header a {{ color: #7c2d12; font-weight: 700; text-decoration: none; }}
nav {{ display: flex; gap: 16px; align-items: center; }}
main {{ padding-bottom: 48px; }}
h1 {{ font-size: 1.6rem; margin: 0 0 12px; }}
h2 {{ font-size: 1.15rem; margin: 0 0 8px; }}
section {{
  background: #fffdf8; border: 1px solid #e6dfd2; border-radius: 12px;
  padding: 16px 18px; margin: 16px 0;
}}
label {{ display: block; margin: 12px 0; font-size: 0.92rem; }}
.choice {{ border: 1px solid #e6dfd2; border-radius: 8px; padding: 8px 10px; }}
.choice input {{ width: auto; display: inline-block; margin: 0 8px 0 0; }}
.choice small {{ display: block; margin: 4px 0 0 24px; color: #57534e; font-weight: 400; }}
fieldset {{ border: 0; margin: 12px 0; padding: 0; }}
legend {{ font-size: 0.92rem; margin-bottom: 8px; }}
details {{ margin: 16px 0; }}
summary {{ cursor: pointer; font-weight: 700; }}
input, select {{
  display: block; width: 100%; margin-top: 4px; padding: 8px 10px;
  border: 1px solid #d6d0c4; border-radius: 8px; background: #fff; font: inherit;
}}
button, .button {{
  display: inline-block; background: #7c2d12; color: #fffdf8; border: 0; border-radius: 8px;
  padding: 8px 14px; text-decoration: none; font: inherit; cursor: pointer;
}}
button[disabled] {{ background: #a8a29e; cursor: not-allowed; }}
table {{ width: 100%; border-collapse: collapse; }}
th, td {{
  text-align: left; padding: 8px 6px;
  border-bottom: 1px solid #efe8dc; vertical-align: top;
}}
tr.is-failed {{ background: #fde8e6; }}
tr.is-failed td, .is-failed {{ color: #9f1239; font-weight: 700; }}
.hint {{ color: #57534e; }}
.error {{ background: #fde8e6; color: #9f1239; padding: 8px 10px; border-radius: 8px; }}
.flash {{ background: #ecfdf3; color: #14532d; padding: 8px 10px; border-radius: 8px; }}
.flash.error {{ background: #fde8e6; color: #9f1239; }}
.reveal {{ border: 1px solid #7c2d12; }}
.reveal code {{ display: block; padding: 10px; background: #fff; word-break: break-all; }}
.row {{ display: flex; justify-content: space-between; gap: 12px; align-items: center; }}
.inline {{ display: inline; }}
.actions form {{ display: inline; margin-right: 18px; }}
.actions button {{ background: transparent; color: #7c2d12; padding: 0; }}
a.danger, button.danger {{
  color: #9f1239; background: transparent; font-weight: 700; margin-left: 12px;
}}
a.quiet {{ margin-left: 12px; background: transparent; color: #7c2d12; }}
.guide a {{ color: #7c2d12; }}
[hidden] {{ display: none !important; }}
</style>
</head>
<body>
<header><a href="/">Inkpost</a><span>账号控制台</span></header>
<main>
{body}
</main>
</body>
</html>
"""
