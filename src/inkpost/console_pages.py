"""Server-rendered pages for the account console. No frontend build."""

from __future__ import annotations

import html

from inkpost.vault import AccountRecord, TokenInfo

_GUIDES: tuple[dict[str, str], ...] = (
    {
        "id": "126",
        "title": "网易 126",
        "href": "https://mail.126.com/",
        "link": "打开 mail.126.com",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.126.com/'>mail.126.com</a>。</li>"
            "<li>设置 → POP3/SMTP/IMAP，开启 IMAP/SMTP。</li>"
            "<li>按页面提示用短信设置客户端授权码。授权码不是网页登录密码。</li>"
            "<li>Sign in at mail.126.com, open Settings → POP3/SMTP/IMAP, turn IMAP/SMTP on, "
            "and create a client authorization code.</li>"
            "<li>服务器 / servers: imap.126.com:993 and smtp.126.com:465, implicit TLS.</li>"
            "</ol>"
        ),
    },
    {
        "id": "163",
        "title": "网易 163",
        "href": "https://mail.163.com/",
        "link": "打开 mail.163.com",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.163.com/'>mail.163.com</a>。</li>"
            "<li>设置 → POP3/SMTP/IMAP，开启 IMAP/SMTP，用短信设置客户端授权码。</li>"
            "<li>Sign in at mail.163.com and create a client authorization code "
            "the same way as 126.</li>"
            "<li>服务器 / servers: imap.163.com:993 and smtp.163.com:465, implicit TLS.</li>"
            "</ol>"
        ),
    },
    {
        "id": "qq",
        "title": "QQ 邮箱",
        "href": "https://mail.qq.com/",
        "link": "打开 mail.qq.com",
        "body": (
            "<ol>"
            "<li>登录 <a href='https://mail.qq.com/'>mail.qq.com</a>。</li>"
            "<li>设置 → 账号与安全，开启 IMAP/SMTP，生成授权码（短信验证）。</li>"
            "<li>说明：<a href='https://service.mail.qq.com/detail/0/75'>"
            "QQ 邮箱 IMAP 帮助</a>。</li>"
            "<li>Sign in at mail.qq.com → Settings → Account &amp; Security, enable IMAP/SMTP, "
            "and generate an authorization code.</li>"
            "<li>服务器 / servers: imap.qq.com:993 and smtp.qq.com:465, implicit TLS.</li>"
            "</ol>"
        ),
    },
    {
        "id": "custom",
        "title": "自定义 / Custom",
        "href": "",
        "link": "",
        "body": (
            "<p>填写 IMAP 和 SMTP 主机。端口默认 993 / 465，隐式 TLS。"
            " Fill in the IMAP and SMTP hosts. Ports default to 993 and 465, implicit TLS.</p>"
        ),
    },
)


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def render_login(*, csrf: str, error: str | None) -> str:
    return _layout(
        "登录",
        f"""
        <h1>登录 / Sign in</h1>
        {_error(error)}
        <form method="post" action="/login" autocomplete="off">
          {_csrf(csrf)}
          <label>管理员口令 / Admin password
            <input type="password" name="password" required autocomplete="current-password">
          </label>
          <button type="submit">登录 / Sign in</button>
        </form>
        """,
    )


def render_setup(*, csrf: str, error: str | None) -> str:
    return _layout(
        "设置口令",
        f"""
        <h1>设置管理员口令 / Set the admin password</h1>
        <p class="hint">只保存哈希。口令至少 8 位。会话 cookie 是 HttpOnly、SameSite=Lax，
        不设 Secure，因为控制台走局域网明文 HTTP。</p>
        <p class="hint">一次性设置码打印在启动控制台的终端日志里，不会出现在本页。
        The one-time setup code was printed in the server log. It is not shown here.</p>
        {_error(error)}
        <form method="post" action="/setup" autocomplete="off">
          {_csrf(csrf)}
          <label>设置码 / Setup code
            <input name="setup_code" required autocomplete="off" spellcheck="false">
          </label>
          <label>口令 / Password
            <input type="password" name="password" required minlength="8"
              autocomplete="new-password">
          </label>
          <label>再输入一次 / Confirm
            <input type="password" name="confirm" required minlength="8"
              autocomplete="new-password">
          </label>
          <button type="submit">保存并进入 / Save and continue</button>
        </form>
        """,
    )


def render_home(
    *,
    csrf: str,
    accounts: tuple[AccountRecord, ...],
    tokens: tuple[TokenInfo, ...],
    flashes: list[tuple[str, str]],
    reveal: str | None,
) -> str:
    rows = "\n".join(_account_row(item, csrf) for item in accounts) or (
        "<tr><td colspan='6' class='hint'>还没有账号。 / No accounts yet.</td></tr>"
    )
    token_rows = "\n".join(_token_row(item, csrf) for item in tokens) or (
        "<tr><td colspan='4' class='hint'>还没有 token。 / No tokens yet.</td></tr>"
    )
    return _layout(
        "控制台",
        f"""
        {_toolbar(csrf)}
        {_flashes(flashes)}
        {_reveal(reveal)}
        <section>
          <div class="row">
            <h1>账号 / Accounts</h1>
            <a class="button" href="/accounts/new">添加账号 / Add account</a>
          </div>
          <table>
            <thead><tr><th>账号</th><th>地址</th><th>类型</th><th>权限</th><th>状态</th><th></th></tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        <section>
          <h2>MCP token</h2>
          <p class="hint">HTTP <code>/mcp</code> 必须带 <code>Authorization: Bearer</code>。
          完整 token 只显示一次，这里只留前缀和哈希。stdio 不需要 token。</p>
          <form method="post" action="/tokens" class="inline">
            {_csrf(csrf)}
            <label>名称 / Label
              <input name="label" maxlength="40" placeholder="grok">
            </label>
            <button type="submit">生成 / Create</button>
          </form>
          <table>
            <thead><tr><th>名称</th><th>前缀</th><th>创建</th><th></th></tr></thead>
            <tbody>{token_rows}</tbody>
          </table>
        </section>
        """,
    )


def render_account_form(
    *,
    csrf: str,
    editing: bool,
    error: str | None,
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
    title = "编辑账号 / Edit account" if editing else "添加账号 / Add account"
    id_field = (
        f"<p>id <code>{esc(account_id)}</code></p>"
        f"<input type='hidden' name='account_id' value='{esc(account_id)}'>"
        if editing
        else (
            "<label>id <input name='account_id' required value='"
            + esc(account_id)
            + "' autocomplete='off'></label>"
        )
    )
    code_hint = (
        "留空表示不修改。不会回显已保存的授权码。 / "
        "Leave blank to keep the saved code. It is never shown."
        if editing
        else "只在 IMAP 和 SMTP 都登录成功后保存。 / Saved only after IMAP and SMTP both accept it."
    )
    required = "" if editing else " required"
    options = "\n".join(
        f"<option value='{item}'{' selected' if item == provider else ''}>{item}</option>"
        for item in ("126", "163", "qq", "custom")
    )
    modes = "\n".join(
        f"<option value='{item}'{' selected' if item == mode else ''}>{item}</option>"
        for item in ("readonly", "draft", "full")
    )
    guides = "\n".join(_guide(item, provider) for item in _GUIDES)
    custom_hidden = "" if provider == "custom" else " hidden"
    outlook = "" if editing else _outlook()
    return _layout(
        title,
        f"""
        {_toolbar(csrf)}
        {outlook}
        <h1>{title}</h1>
        {_error(error)}
        <form method="post" action="{action}" autocomplete="off">
          {_csrf(csrf)}
          <label>类型 / Provider
            <select name="provider" id="provider">{options}</select>
          </label>
          {guides}
          {id_field}
          <label>地址 / Address
            <input name="address" type="email" required value="{esc(address)}" autocomplete="off">
          </label>
          <label>权限 / Mode
            <select name="mode">{modes}</select>
          </label>
          <div data-custom-field{custom_hidden}>
            <label>IMAP host <input name="imap_host" value="{esc(imap_host)}"></label>
            <label>IMAP port <input name="imap_port" value="{esc(imap_port)}"></label>
            <label>SMTP host <input name="smtp_host" value="{esc(smtp_host)}"></label>
            <label>SMTP port <input name="smtp_port" value="{esc(smtp_port)}"></label>
          </div>
          <label>授权码 / Authorization code
            <input type="password" name="authorization_code" autocomplete="off"
              spellcheck="false"{required}>
          </label>
          <p class="hint">{code_hint}</p>
          <button type="submit">保存 / Save</button>
        </form>
        <script>
        (function () {{
          var select = document.getElementById("provider");
          if (!select) return;
          function sync() {{
            var value = select.value;
            document.querySelectorAll("[data-guide]").forEach(function (node) {{
              node.hidden = node.getAttribute("data-guide") !== value;
            }});
            document.querySelectorAll("[data-custom-field]").forEach(function (node) {{
              node.hidden = value !== "custom";
            }});
          }}
          select.addEventListener("change", sync);
          sync();
        }})();
        </script>
        """,
    )


def _outlook() -> str:
    return """
    <section class="outlook">
      <button type="button" disabled>登录微软 / Sign in with Microsoft</button>
      <p class="hint">占位按钮。阶段二才会做 Outlook / OAuth，当前不会连接微软。
      Placeholder only. Outlook sign-in is Stage 2 and does not contact Microsoft.</p>
    </section>
    """


def _guide(item: dict[str, str], selected: str) -> str:
    hidden = "" if item["id"] == selected else " hidden"
    link = ""
    if item["href"]:
        link = f"<p><a href='{esc(item['href'])}'>{esc(item['link'])}</a></p>"
    return (
        f"<section class='guide' data-guide='{esc(item['id'])}'{hidden}>"
        f"<h2>{esc(item['title'])}</h2>{link}{item['body']}</section>"
    )


def _account_row(item: AccountRecord, csrf: str) -> str:
    failed = item.status == "auth_failed"
    row_class = " class='is-failed'" if failed else ""
    if failed:
        status = "<span class='is-failed'>授权失败 / authorization failed</span>"
    elif item.status == "ok":
        status = "正常 / ok"
    else:
        status = "未检测 / unknown"
    retest = (
        f"<form method='post' action='/accounts/{esc(item.id)}/retest' class='inline'>"
        f"{_csrf(csrf)}<button type='submit'>重新测试 / Retest</button></form>"
    )
    delete = (
        f"<form method='post' action='/accounts/{esc(item.id)}/delete' class='inline'>"
        f"{_csrf(csrf)}<button type='submit'>删除 / Delete</button></form>"
    )
    return (
        f"<tr{row_class}>"
        f"<td><a href='/accounts/{esc(item.id)}/edit'>{esc(item.id)}</a></td>"
        f"<td>{esc(item.address)}</td><td>{esc(item.provider)}</td><td>{esc(item.mode)}</td>"
        f"<td>{status}</td><td class='actions'>{retest}{delete}</td></tr>"
    )


def _token_row(item: TokenInfo, csrf: str) -> str:
    revoke = (
        f"<form method='post' action='/tokens/{esc(item.id)}/revoke' class='inline'>"
        f"{_csrf(csrf)}<button type='submit'>吊销 / Revoke</button></form>"
    )
    return (
        f"<tr><td>{esc(item.label)}</td><td><code>{esc(item.prefix)}…</code></td>"
        f"<td>{esc(item.created)}</td><td>{revoke}</td></tr>"
    )


def _reveal(token: str | None) -> str:
    if not token:
        return ""
    return (
        "<section class='reveal'><h2>MCP token</h2>"
        "<p>复制保存。刷新或离开后不能再查看。 / Copy it now. It will not be shown again.</p>"
        f"<code>{esc(token)}</code></section>"
    )


def _flashes(items: list[tuple[str, str]]) -> str:
    return "".join(
        f"<p class='flash {esc(kind)}' role='status'>{esc(text)}</p>" for kind, text in items
    )


def _error(message: str | None) -> str:
    if not message:
        return ""
    return f"<p class='error' role='alert'>{esc(message)}</p>"


def _csrf(token: str) -> str:
    return f"<input type='hidden' name='csrf' value='{esc(token)}'>"


def _toolbar(csrf: str) -> str:
    return (
        "<nav><a href='/'>账号 / Accounts</a>"
        f"<form method='post' action='/logout' class='inline'>{_csrf(csrf)}"
        "<button type='submit'>退出 / Log out</button></form></nav>"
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
header a {{ color: #7c2d12; font-weight: 700; text-decoration: none; letter-spacing: 0.04em; }}
nav {{ display: flex; gap: 16px; align-items: center; }}
main {{ padding-bottom: 48px; }}
h1 {{ font-size: 1.6rem; margin: 0 0 12px; }}
h2 {{ font-size: 1.15rem; margin: 0 0 8px; }}
section {{
  background: #fffdf8; border: 1px solid #e6dfd2; border-radius: 12px;
  padding: 16px 18px; margin: 16px 0;
}}
label {{ display: block; margin: 12px 0; font-size: 0.92rem; }}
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
.actions form {{ display: inline; margin-right: 6px; }}
.actions button {{ background: transparent; color: #7c2d12; padding: 0; }}
.guide a {{ color: #7c2d12; }}
[hidden] {{ display: none !important; }}
</style>
</head>
<body>
<header><a href="/">Inkpost</a><span>账号控制台 / Console</span></header>
<main>
{body}
</main>
</body>
</html>
"""
