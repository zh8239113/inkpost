"""Server-rendered pages for the account console. No frontend build."""

from __future__ import annotations

from inkpost.console_theme import card_shell, esc, page_shell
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


def render_login(*, csrf: str, error: str | None) -> str:
    return card_shell(
        "登录",
        f"""
        <h1>登录</h1>
        <p class="page-desc">输入管理员口令进入局域网邮箱控制台。</p>
        {_error(error)}
        <form method="post" action="/login" autocomplete="off">
          {_csrf(csrf)}
          <label>管理员口令
            <input type="password" name="password" required autocomplete="current-password">
          </label>
          <p class="hint">这是打开控制台的口令，不是邮箱密码。</p>
          <button type="submit" class="full-width">登录</button>
        </form>
        """,
    )


def render_setup(*, csrf: str, error: str | None) -> str:
    return card_shell(
        "设置口令",
        f"""
        <h1>设置管理员口令</h1>
        <p class="page-desc">口令至少 8 位，只保存加密后的结果，页面上不会再显示。</p>
        <p class="hint">一次性设置码在服务启动日志里（例如 <code>docker logs inkpost</code>），
        不会出现在本页。</p>
        {_error(error)}
        <form method="post" action="/setup" autocomplete="off">
          {_csrf(csrf)}
          <label>设置码
            <input name="setup_code" required autocomplete="off" spellcheck="false">
          </label>
          <p class="hint">把启动日志里那一串设置码填在这里。</p>
          <label>口令
            <input type="password" name="password" required minlength="8"
              autocomplete="new-password">
          </label>
          <label>再输入一次
            <input type="password" name="confirm" required minlength="8"
              autocomplete="new-password">
          </label>
          <button type="submit" class="full-width">保存并进入</button>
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
    problem = f"<p class='error' role='alert'>{esc(error)}</p>" if error else ""
    if not txn:
        body = problem or "<p class='hint'>没有可以确认的授权请求。</p>"
    elif not needs_password:
        body = f"""
        {problem}
        <p>客户端 <strong>{esc(client_name)}</strong></p>
        <p>回调地址 <code>{esc(redirect_uri)}</code></p>
        <p class="hint">请先在控制台设置管理员口令，再回到这里同意授权。</p>
        <form method="post" action="/oauth/consent">
          <input type="hidden" name="csrf" value="{esc(csrf)}">
          <input type="hidden" name="txn" value="{esc(txn)}">
          <div class="form-actions">
            <button type="submit" name="decision" value="deny"
              class="button secondary">拒绝</button>
          </div>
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
          <div class="form-actions">
            <button type="submit" name="decision" value="allow">同意授权</button>
            <button type="submit" name="decision" value="deny"
              class="button secondary">拒绝</button>
          </div>
        </form>
        """
    return card_shell(
        "授权",
        f"<h1>授权访问</h1>{body}",
        linked_brand=False,
        subtitle="邮箱 MCP 授权",
        include_script=False,
    )


def render_oauth_return(*, redirect_uri: str) -> str:
    """200 page that navigates to the client. A form 302 is blocked by CSP in Chrome."""
    href = esc(redirect_uri)
    meta = f'<meta http-equiv="refresh" content="0;url={href}">\n'
    return card_shell(
        "返回客户端",
        f"""
        <h1>返回客户端</h1>
        <p>正在返回客户端。</p>
        <p class="hint">如果没有自动跳转，请点下面的链接。</p>
        <div class="form-actions">
          <a class="button" href="{href}">返回客户端</a>
        </div>
        """,
        linked_brand=False,
        subtitle="邮箱 MCP 授权",
        extra_head=meta,
        include_script=False,
    )


def render_home(
    *,
    csrf: str,
    accounts: tuple[AccountRecord, ...],
    flashes: list[tuple],
    send_email: bool,
    oauth_enabled: bool = False,
) -> str:
    if accounts:
        rows = "\n".join(_account_row(item, csrf, send_email=send_email) for item in accounts)
        listing = f"""
        <section class="panel">
          <table>
            <thead>
              <tr><th>邮箱地址</th><th>类型</th><th>权限</th><th>状态</th><th>操作</th></tr>
            </thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        """
    else:
        listing = """
        <section class="panel">
          <div class="empty-state">
            <div>
              <p class="hint">还没有账号。</p>
              <p class="hint">
                加好邮箱后，到 <a href="/tokens">访问令牌</a> 生成令牌，填进 AI 助手。
              </p>
            </div>
            <a class="button" href="/accounts/new">添加账号</a>
          </div>
        </section>
        """
    return page_shell(
        "邮箱账号",
        f"""
        {_flashes(flashes)}
        <div class="page-header">
          <div>
            <h1>邮箱账号</h1>
            <p class="page-desc">管理交给 AI 助手访问的邮箱账号与读写权限。</p>
            <p class="hint">
              加好邮箱后，到 <a href="/tokens">访问令牌</a> 生成令牌，填进 AI 助手。
            </p>
          </div>
          <a class="button" href="/accounts/new">添加账号</a>
        </div>
        {listing}
        """,
        csrf=csrf,
        active="accounts",
        oauth_enabled=oauth_enabled,
    )


def render_tokens(
    *,
    csrf: str,
    tokens: tuple[TokenInfo, ...],
    flashes: list[tuple],
    reveal: str | None,
    mcp_url: str,
    oauth_enabled: bool = False,
) -> str:
    if tokens:
        rows = "\n".join(_token_row(item) for item in tokens)
        listing = f"""
        <section class="panel">
          <h2>已有令牌</h2>
          <table>
            <thead>
              <tr><th>名称</th><th>开头</th><th>创建时间</th><th>操作</th></tr>
            </thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        """
    else:
        listing = """
        <section class="panel">
          <h2>已有令牌</h2>
          <p class="hint">还没有令牌。</p>
        </section>
        """
    return page_shell(
        "访问令牌",
        f"""
        {_flashes(flashes)}
        <div class="page-header">
          <div>
            <h1>访问令牌</h1>
            <p class="page-desc">生成并管理 AI 助手连接 MCP 服务器的访问令牌。</p>
          </div>
        </div>
        {_reveal(reveal)}
        <section class="panel">
          <h2>MCP 地址</h2>
          <div class="copy-box">
            <code>{esc(mcp_url)}</code>
            <button type="button" class="button secondary small" data-copy>复制</button>
          </div>
          <p class="hint">在 AI 助手（例如 Grok）里添加 MCP 服务器，地址填上面这个
          （注意是 MCP 的端口，不是控制台的端口），认证选 Bearer token，填你生成的令牌。</p>
          <p class="hint">配了 HTTPS 域名就填 <code>https://你的域名/mcp</code>。
          只给 MCP 端口做反向代理，不要反代控制台。</p>
        </section>
        <section class="panel">
          <h2>生成令牌</h2>
          <form method="post" action="/tokens">
            {_csrf(csrf)}
            <label>名称
              <input name="label" maxlength="40" placeholder="例如：家里的 Grok">
            </label>
            <p class="hint">只是方便你辨认，例如这台手机或这个机器人。完整令牌只显示一次。</p>
            <div class="form-actions">
              <button type="submit">生成令牌</button>
            </div>
          </form>
        </section>
        {listing}
        """,
        csrf=csrf,
        active="tokens",
        oauth_enabled=oauth_enabled,
    )


def render_oauth_clients_page(
    *,
    csrf: str,
    oauth_clients: tuple[tuple[str, str, str, str], ...],
    flashes: list[tuple],
    oauth_enabled: bool = False,
) -> str:
    if not oauth_enabled and not oauth_clients:
        content = """
        <section class="panel">
          <p class="hint">OAuth 未开启。如需让支持 OAuth 的客户端直接授权连接，请在配置里设置
          <code>public_url</code>（或环境变量 <code>INKPOST_PUBLIC_URL</code>）。</p>
        </section>
        """
    elif not oauth_clients:
        content = """
        <section class="panel">
          <p class="hint">还没有通过 OAuth 授权的客户端。</p>
        </section>
        """
    else:
        rows = "\n".join(_oauth_client_row(*item) for item in oauth_clients)
        content = f"""
        <section class="panel">
          <table>
            <thead>
              <tr><th>客户端</th><th>注册时间</th><th>最近使用</th><th>操作</th></tr>
            </thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        """
    return page_shell(
        "已授权的客户端",
        f"""
        {_flashes(flashes)}
        <div class="page-header">
          <div>
            <h1>已授权的客户端</h1>
            <p class="page-desc">
              通过 OAuth 连接的客户端。吊销后，它的访问令牌和刷新令牌会立刻失效。
            </p>
          </div>
        </div>
        {content}
        """,
        csrf=csrf,
        active="oauth-clients",
        oauth_enabled=oauth_enabled,
    )


def render_account_form(
    *,
    csrf: str,
    editing: bool,
    error: str | None,
    detail: str | None = None,
    send_email: bool = True,
    oauth_enabled: bool = False,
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
    desc = (
        "修改邮箱连接设置、读写权限或更换客户端授权码。"
        if editing
        else "验证邮箱收发连接并加密保存客户端授权码。"
    )
    number = (
        "<div class='account-meta'>"
        f"<p>编号 <code>{esc(account_id)}</code></p>"
        "<p class='hint'>编号是自动生成的。调用工具时也可以直接填完整邮箱地址。</p>"
        "</div>"
        if editing
        else ""
    )
    code_hint = (
        "留空表示不修改。页面不会显示已经保存的授权码。"
        if editing
        else "收信和发信都验证成功后才会保存。"
    )
    required = "" if editing else " required"
    segments = "\n".join(_provider_segment(value, label, provider) for value, label in _PROVIDERS)
    modes = "\n".join(_mode_choices(mode, send_email=send_email))
    guides = "\n".join(_guide(item, provider, opened=not editing) for item in _GUIDES)
    advanced_hidden = "" if provider == "custom" else " hidden"
    placeholder = _PLACEHOLDERS.get(provider, "name@example.com")
    outlook = "" if editing else _outlook()
    return page_shell(
        title,
        f"""
        <div class="page-header">
          <div>
            <h1>{title}</h1>
            <p class="page-desc">{desc}</p>
          </div>
        </div>
        {_error(error, detail)}
        <section class="panel">
          <form method="post" action="{action}" autocomplete="off">
            {_csrf(csrf)}
            {number}
            <fieldset>
              <legend>邮箱类型</legend>
              <div class="segmented" role="radiogroup" aria-label="邮箱类型">
                {segments}
              </div>
              <p class="hint">选择邮箱服务商。126、163、QQ 的服务器不用自己填。</p>
            </fieldset>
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
              <div class="choices">
                {modes}
              </div>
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
            <div class="form-actions">
              <button type="submit">保存</button>
              <a class="button secondary" href="/">取消</a>
            </div>
          </form>
        </section>
        {outlook}
        {_account_form_script()}
        """,
        csrf=csrf,
        active="accounts" if editing else "accounts-new",
        oauth_enabled=oauth_enabled,
    )


def render_confirm(
    *,
    csrf: str,
    title: str,
    message: str,
    action: str,
    confirm_label: str,
    cancel_href: str = "/",
) -> str:
    return card_shell(
        title,
        f"""
        <h1>{esc(title)}</h1>
        <p>{esc(message)}</p>
        <form method="post" action="{esc(action)}" class="confirm-actions">
          {_csrf(csrf)}
          <button class="danger" type="submit">{esc(confirm_label)}</button>
          <a class="button secondary" href="{esc(cancel_href)}">取消</a>
        </form>
        """,
        linked_brand=True,
    )


def _provider_segment(value: str, label: str, selected: str) -> str:
    checked = " checked" if value == selected else ""
    return (
        "<label class='seg-option'>"
        f"<input type='radio' name='provider' value='{esc(value)}'{checked}>"
        f"<span>{esc(label)}</span>"
        "</label>"
    )


def _mode_choices(selected: str, *, send_email: bool) -> list[str]:
    items: list[str] = []
    for value, label, hint in _MODES:
        if value == "full" and not send_email:
            hint = (
                "在可存草稿之外，还可以发信。现在发信功能未开启，选了也发不出去。"
                "要发信，需要在配置文件里设置 [features] send_email = true 后重启。"
            )
        checked = " checked" if value == selected else ""
        items.append(
            f"<label class='choice'><input type='radio' name='mode' value='{value}'{checked}>"
            f"<span>{esc(label)}</span><small>{esc(hint)}</small></label>"
        )
    return items


def _outlook() -> str:
    return '<p class="hint outlook-note">微软邮箱（Outlook）登录还没做好，暂时不能添加。</p>'


def _guide(item: dict[str, str], selected: str, *, opened: bool = False) -> str:
    hidden = "" if item["id"] == selected else " hidden"
    open_attr = " open" if opened else ""
    link = ""
    if item["href"]:
        link = (
            f"<p><a href='{esc(item['href'])}' target='_blank' "
            f"rel='noopener noreferrer'>{esc(item['link'])}</a></p>"
        )
    return (
        f"<details class='guide' data-guide='{esc(item['id'])}'{open_attr}{hidden}>"
        f"<summary>怎么拿授权码：{esc(item['title'])}</summary>"
        f"{link}{item['body']}</details>"
    )


def _account_form_script() -> str:
    return """
    <script>
    (function () {
      var radios = document.querySelectorAll("input[name='provider']");
      var address = document.getElementById("address");
      var advanced = document.getElementById("advanced");
      var examples = {
        "126": "yourname@126.com",
        "163": "yourname@163.com",
        "qq": "yourname@qq.com",
        "custom": "name@example.com"
      };
      if (!radios.length) return;
      function currentProvider() {
        for (var i = 0; i < radios.length; i++) {
          if (radios[i].checked) return radios[i].value;
        }
        return "126";
      }
      function sync() {
        var value = currentProvider();
        document.querySelectorAll("[data-guide]").forEach(function (node) {
          node.hidden = node.getAttribute("data-guide") !== value;
        });
        if (address && examples[value]) address.placeholder = examples[value];
        if (advanced) advanced.hidden = value !== "custom";
      }
      radios.forEach(function (radio) {
        radio.addEventListener("change", sync);
      });
      sync();
    })();
    </script>
    """


def _account_row(item: AccountRecord, csrf: str, *, send_email: bool) -> str:
    failed = item.status == "auth_failed"
    row_class = " class='is-failed'" if failed else ""
    if failed:
        status = (
            "<span class='badge badge-failed is-failed'><span class='dot'></span>授权失败</span>"
        )
    elif item.status == "ok":
        status = "<span class='badge badge-ok'><span class='dot'></span>正常</span>"
    else:
        status = "<span class='badge badge-muted'><span class='dot'></span>未检测</span>"
    retest = (
        f"<form method='post' action='/accounts/{esc(item.id)}/retest' class='inline'>"
        f"{_csrf(csrf)}<button type='submit' class='button secondary small'>重新测试</button>"
        "</form>"
    )
    delete = f"<a class='danger' href='/accounts/{esc(item.id)}/delete'>删除</a>"
    kind = _PROVIDER_LABEL.get(item.provider, item.provider)
    permission = _MODE_LABEL.get(item.mode, item.mode)
    if item.mode == "full" and not send_email:
        permission = "可发信（总开关未开）"
    return (
        f"<tr{row_class}>"
        f"<td data-label='邮箱地址'><div class='cell-stack'>"
        f"<a class='account-link' href='/accounts/{esc(item.id)}/edit'>{esc(item.address)}</a>"
        f"<div class='hint'>编号 {esc(item.id)}</div></div></td>"
        f"<td data-label='类型'>{esc(kind)}</td>"
        f"<td data-label='权限'>{esc(permission)}</td>"
        f"<td data-label='状态'>{status}</td>"
        f"<td data-label='操作' class='actions'>{retest}{delete}</td></tr>"
    )


def _time_tag(value: str) -> str:
    if len(value) >= 10 and value[:4].isdigit() and value[4] == "-":
        safe = esc(value)
        return f'<time datetime="{safe}">{safe}</time>'
    return esc(value)


def _token_row(item: TokenInfo) -> str:
    revoke = f"<a class='danger' href='/tokens/{esc(item.id)}/revoke'>吊销</a>"
    return (
        "<tr>"
        f"<td data-label='名称'>{esc(item.label)}</td>"
        f"<td data-label='开头'><code>{esc(item.prefix)}…</code></td>"
        f"<td data-label='创建时间'>{_time_tag(item.created)}</td>"
        f"<td data-label='操作' class='actions'>{revoke}</td>"
        "</tr>"
    )


def _oauth_client_row(client_id: str, name: str, registered: str, used: str) -> str:
    revoke = f"<a class='danger' href='/oauth-clients/{esc(client_id)}/revoke'>吊销</a>"
    return (
        "<tr>"
        f"<td data-label='客户端'>{esc(name)}</td>"
        f"<td data-label='注册时间'>{_time_tag(registered)}</td>"
        f"<td data-label='最近使用'>{_time_tag(used)}</td>"
        f"<td data-label='操作' class='actions'>{revoke}</td>"
        "</tr>"
    )


def _reveal(token: str | None) -> str:
    if not token:
        return ""
    return (
        "<section class='reveal'>"
        "<h2>请立刻复制这个令牌</h2>"
        "<p class='hint'>只显示这一次。刷新或离开后不能再查看。"
        "把它填进 AI 助手的 Bearer token。</p>"
        "<div class='copy-box'>"
        f"<code>{esc(token)}</code>"
        "<button type='button' class='button secondary small' data-copy>复制</button>"
        "</div>"
        "</section>"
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


def _csrf(token: str) -> str:
    return f"<input type='hidden' name='csrf' value='{esc(token)}'>"
