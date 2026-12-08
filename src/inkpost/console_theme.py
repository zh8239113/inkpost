"""Shared macOS-inspired frosted-glass theme and layout shells for Inkpost."""

from __future__ import annotations

import html


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


LOGO_SVG = (
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" '
    'stroke="currentColor" stroke-width="1.9" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<rect x="2.5" y="4.5" width="19" height="15" rx="3"></rect>'
    '<path d="M3.5 6.5 12 12.6l8.5-6.1"></path>'
    "</svg>"
)

CHEVRON_SVG = (
    '<svg class="nav-chevron" viewBox="0 0 16 16" width="14" height="14" fill="none" '
    'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true">'
    '<path d="M6 3.75 10.25 8 6 12.25"></path>'
    "</svg>"
)

THEME_CSS = """
:root {
  color-scheme: light;
  --background: #eef2f7;
  --foreground: #1d1d1f;
  --card: rgba(255, 255, 255, 0.64);
  --card-solid: rgba(255, 255, 255, 0.82);
  --card-foreground: #1d1d1f;
  --sidebar: rgba(247, 249, 253, 0.68);
  --muted: rgba(120, 128, 144, 0.11);
  --muted-foreground: #5e6470;
  --border: rgba(28, 34, 46, 0.11);
  --border-subtle: rgba(28, 34, 46, 0.07);
  --input: rgba(255, 255, 255, 0.78);
  --input-border: rgba(28, 34, 46, 0.17);
  --primary: #0a84ff;
  --primary-hover: #0070e0;
  --primary-foreground: #ffffff;
  --primary-soft: rgba(10, 132, 255, 0.13);
  --secondary: rgba(255, 255, 255, 0.74);
  --secondary-hover: rgba(255, 255, 255, 0.94);
  --secondary-foreground: #1d1d1f;
  --destructive: #d70015;
  --destructive-hover: #b80012;
  --destructive-foreground: #ffffff;
  --destructive-soft: rgba(215, 0, 21, 0.09);
  --success: #18794e;
  --success-soft: rgba(24, 121, 78, 0.11);
  --dot-ok: #28cd41;
  --dot-failed: #ff3b30;
  --dot-muted: #8e8e93;
  --blob-1: rgba(164, 198, 248, 0.42);
  --blob-2: rgba(196, 210, 242, 0.36);
  --blob-3: rgba(178, 222, 232, 0.30);
  --radius: 12px;
  --radius-sm: 8px;
  --shadow: 0 8px 28px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
  --shadow-sm: 0 1px 3px rgba(15, 23, 42, 0.07);
  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-5: 20px;
  --space-6: 28px;
  --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC",
    "Hiragino Sans GB", "Noto Sans SC", sans-serif;
  --font-mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
}

@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --background: #11141a;
    --foreground: #f2f4f8;
    --card: rgba(30, 34, 43, 0.66);
    --card-solid: rgba(38, 43, 54, 0.86);
    --card-foreground: #f2f4f8;
    --sidebar: rgba(24, 27, 35, 0.72);
    --muted: rgba(255, 255, 255, 0.08);
    --muted-foreground: #9aa1ae;
    --border: rgba(255, 255, 255, 0.11);
    --border-subtle: rgba(255, 255, 255, 0.07);
    --input: rgba(18, 21, 28, 0.72);
    --input-border: rgba(255, 255, 255, 0.16);
    --primary: #409cff;
    --primary-hover: #5cabff;
    --primary-foreground: #ffffff;
    --primary-soft: rgba(64, 156, 255, 0.18);
    --secondary: rgba(255, 255, 255, 0.08);
    --secondary-hover: rgba(255, 255, 255, 0.14);
    --secondary-foreground: #f2f4f8;
    --destructive: #ff6961;
    --destructive-hover: #ff827b;
    --destructive-foreground: #1a0b0a;
    --destructive-soft: rgba(255, 105, 97, 0.15);
    --success: #4cc38a;
    --success-soft: rgba(76, 195, 138, 0.15);
    --dot-ok: #30d158;
    --dot-failed: #ff6961;
    --dot-muted: #8e8e93;
    --blob-1: rgba(36, 82, 148, 0.28);
    --blob-2: rgba(54, 68, 120, 0.22);
    --blob-3: rgba(30, 92, 108, 0.20);
    --shadow: 0 10px 32px rgba(0, 0, 0, 0.34), 0 1px 2px rgba(0, 0, 0, 0.24);
    --shadow-sm: 0 1px 3px rgba(0, 0, 0, 0.28);
  }
}

* {
  box-sizing: border-box;
}

[hidden] {
  display: none !important;
}

html {
  min-height: 100%;
  background-color: var(--background);
}

body {
  margin: 0;
  min-height: 100%;
  min-height: 100vh;
  position: relative;
  background-color: var(--background);
  color: var(--foreground);
  font: 14.5px/1.55 var(--font-sans);
  -webkit-font-smoothing: antialiased;
}

body::before {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -1;
  pointer-events: none;
  background-color: var(--background);
  background-image:
    radial-gradient(50vh circle at 14% 18%, var(--blob-1), transparent 70%),
    radial-gradient(52vh circle at 86% 22%, var(--blob-2), transparent 70%),
    radial-gradient(42vh circle at 65% 66%, var(--blob-3), transparent 70%);
  background-repeat: no-repeat;
}

a {
  color: var(--primary);
  text-decoration: none;
}

a:hover {
  text-decoration: underline;
}

code, pre {
  font-family: var(--font-mono);
  font-size: 0.9em;
}

code {
  padding: 2px 6px;
  border-radius: 5px;
  background: var(--muted);
  word-break: break-all;
}

pre {
  margin: var(--space-2) 0 0;
  padding: var(--space-3);
  border-radius: var(--radius-sm);
  background: var(--muted);
  overflow-x: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

/* Shell layout */
.app-shell {
  display: flex;
  min-height: 100vh;
  align-items: stretch;
}

.sidebar {
  width: 220px;
  flex-shrink: 0;
  align-self: stretch;
  min-height: 100vh;
  background: var(--sidebar);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  backdrop-filter: blur(20px) saturate(180%);
  border-right: 1px solid var(--border);
}

.sidebar-inner {
  position: sticky;
  top: 0;
  max-height: 100vh;
  overflow-y: auto;
  padding: var(--space-5) var(--space-3);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.sidebar-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: 0 var(--space-2);
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--foreground);
  text-decoration: none;
}

.brand:hover {
  text-decoration: none;
}

.brand-mark {
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  background: var(--primary-soft);
  color: var(--primary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
}

.brand-title {
  font-weight: 600;
  font-size: 14.5px;
}

.brand-sub {
  font-size: 12px;
  color: var(--muted-foreground);
}

.nav-group {
  margin: 0;
}

.nav-group > summary {
  list-style: none;
  cursor: pointer;
  user-select: none;
  padding: 5px 10px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--muted-foreground);
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-radius: 6px;
}

.nav-group > summary:hover {
  color: var(--foreground);
  background: var(--muted);
}

.nav-group > summary::marker {
  content: "";
}

.nav-group > summary::-webkit-details-marker {
  display: none;
}

.nav-chevron {
  width: 14px;
  height: 14px;
  flex-shrink: 0;
  opacity: 0.78;
  transform: rotate(0deg);
}

.nav-group[open] > summary .nav-chevron {
  transform: rotate(90deg);
}

.nav-items {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 4px;
}

.nav-logout {
  margin: 0;
}

.content-wrap {
  flex: 1;
  min-width: 0;
  padding: var(--space-6) var(--space-6) 56px;
}

.content {
  max-width: 880px;
  margin: 0 auto;
}

/* Centered card shell */
.card-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: var(--space-6) var(--space-4);
  gap: var(--space-4);
}

.auth-card {
  width: min(420px, 100%);
  background: var(--card);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  backdrop-filter: blur(20px) saturate(180%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 24px 26px;
}

.auth-card h1 {
  font-size: 1.28rem;
  margin: 0 0 var(--space-2);
}

/* Headings & page header */
.page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-4);
  margin-bottom: var(--space-5);
}

.page-header h1,
h1 {
  font-size: 1.4rem;
  font-weight: 600;
  margin: 0;
  letter-spacing: -0.01em;
}

.page-desc {
  margin: 4px 0 0;
  color: var(--muted-foreground);
  font-size: 13.5px;
}

h2 {
  font-size: 1.02rem;
  font-weight: 600;
  margin: 0 0 var(--space-2);
}

/* Frosted panels */
section,
.panel {
  background: var(--card);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  backdrop-filter: blur(20px) saturate(180%);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 18px 20px;
  margin: 0 0 var(--space-4);
}

.row {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  align-items: center;
}

/* Forms & controls */
label {
  display: block;
  margin: var(--space-3) 0 var(--space-1);
  font-size: 13.5px;
  font-weight: 500;
}

label:first-child {
  margin-top: 0;
}

input,
select {
  display: block;
  width: 100%;
  margin-top: 5px;
  padding: 8px 11px;
  border: 1px solid var(--input-border);
  border-radius: var(--radius-sm);
  background: var(--input);
  color: var(--foreground);
  font: inherit;
}

input:focus,
select:focus {
  outline: 2px solid var(--primary-soft);
  border-color: var(--primary);
}

.hint {
  color: var(--muted-foreground);
  font-size: 13px;
  margin: 5px 0 0;
}

p {
  margin: var(--space-2) 0;
}

fieldset {
  border: 0;
  margin: var(--space-4) 0;
  padding: 0;
}

legend {
  font-size: 13.5px;
  font-weight: 500;
  margin-bottom: var(--space-2);
}

/* Segmented control for mailbox provider */
.segmented {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 3px;
  padding: 3px;
  background: var(--muted);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  margin-top: 6px;
}

.seg-option {
  margin: 0;
  position: relative;
}

.seg-option input {
  position: absolute;
  opacity: 0;
  width: 1px;
  height: 1px;
  margin: 0;
  pointer-events: none;
}

.seg-option span {
  display: block;
  text-align: center;
  padding: 6px 8px;
  border-radius: 6px;
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  color: var(--muted-foreground);
}

.seg-option input:checked + span {
  background: var(--card-solid);
  color: var(--foreground);
  box-shadow: var(--shadow-sm);
}

.seg-option input:focus-visible + span {
  outline: 2px solid var(--primary);
}

/* Radio choice cards */
.choices {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.choice {
  display: block;
  margin: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  background: var(--secondary);
  cursor: pointer;
}

.choice input {
  width: auto;
  display: inline-block;
  margin: 0 8px 0 0;
  vertical-align: middle;
}

.choice span {
  font-weight: 600;
  vertical-align: middle;
}

.choice small {
  display: block;
  margin: 3px 0 0 22px;
  color: var(--muted-foreground);
  font-weight: 400;
  font-size: 12.5px;
}

/* Collapsible guides */
details.guide {
  margin: var(--space-3) 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--secondary);
  padding: 10px 14px;
}

details.guide > summary {
  cursor: pointer;
  font-weight: 600;
  font-size: 13.5px;
  color: var(--primary);
}

details.guide ol {
  margin: var(--space-2) 0 0;
  padding-left: 20px;
}

details.guide li {
  margin: 4px 0;
}

details.tech {
  margin: var(--space-2) 0 var(--space-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--secondary);
  padding: 8px 12px;
  font-size: 13px;
}

details.tech > summary {
  cursor: pointer;
  font-weight: 500;
  color: var(--muted-foreground);
}

/* Buttons */
button,
.button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  background: var(--primary);
  color: var(--primary-foreground);
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  padding: 7px 14px;
  font: inherit;
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
  cursor: pointer;
  line-height: 1.3;
}

button:hover,
.button:hover {
  background: var(--primary-hover);
  text-decoration: none;
}

button.secondary,
.button.secondary,
a.quiet {
  background: var(--secondary);
  color: var(--secondary-foreground);
  border: 1px solid var(--border);
}

button.secondary:hover,
.button.secondary:hover,
a.quiet:hover {
  background: var(--secondary-hover);
}

button.small,
.button.small {
  padding: 5px 10px;
  font-size: 12.5px;
}

.full-width {
  width: 100%;
  margin-top: var(--space-4);
}

button[disabled] {
  opacity: 0.55;
  cursor: not-allowed;
}

a.danger {
  color: var(--destructive);
  background: transparent;
  border: 0;
  padding: 4px 6px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

a.danger:hover {
  text-decoration: underline;
  background: transparent;
}

button.danger {
  background: var(--destructive);
  color: var(--destructive-foreground);
  border-color: transparent;
}

button.danger:hover {
  background: var(--destructive-hover);
}

.sidebar-nav {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

button.nav-toggle,
.nav-toggle {
  display: none;
}

a.nav-link,
button.nav-link {
  display: flex;
  align-items: center;
  justify-content: flex-start;
  width: 100%;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  color: var(--foreground);
  font: inherit;
  font-size: 14px;
  font-weight: 400;
  line-height: 1.4;
  text-decoration: none;
  background: transparent;
  border: 0;
  text-align: left;
  cursor: pointer;
}

a.nav-link:hover,
button.nav-link:hover {
  background: var(--muted);
  color: var(--foreground);
  text-decoration: none;
}

a.nav-link.is-active,
button.nav-link.is-active {
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}

.form-actions,
.confirm-actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  margin-top: var(--space-4);
}

/* Tables */
table {
  width: 100%;
  border-collapse: collapse;
}

th,
td {
  text-align: left;
  padding: 11px 10px;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
}

th {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--muted-foreground);
  padding-top: 4px;
}

tbody tr:last-child td {
  border-bottom: 0;
}

tr.is-failed {
  background: var(--destructive-soft);
}

.account-link {
  font-weight: 500;
}

.inline {
  display: inline;
}

td.actions {
  text-align: right;
  white-space: nowrap;
}

td.actions form {
  display: inline;
  margin-right: var(--space-2);
}

/* Status badges */
.badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
}

.badge .dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  display: inline-block;
  flex-shrink: 0;
}

.badge-ok .dot {
  background: var(--dot-ok);
}

.badge-failed,
.is-failed {
  color: var(--destructive);
}

.badge-failed .dot {
  background: var(--dot-failed);
}

.badge-muted {
  color: var(--muted-foreground);
}

.badge-muted .dot {
  background: var(--dot-muted);
}

/* Alerts, flashes, reveal, copy box */
.error,
.flash {
  padding: 10px 13px;
  border-radius: var(--radius-sm);
  margin: 0 0 var(--space-3);
  font-size: 13.5px;
  border: 1px solid var(--border);
}

.error,
.flash.error {
  background: var(--destructive-soft);
  color: var(--destructive);
  border-color: var(--destructive-soft);
}

.flash {
  background: var(--success-soft);
  color: var(--success);
  border-color: var(--success-soft);
}

.reveal {
  border-color: var(--primary);
}

.copy-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: 8px 10px;
  margin: var(--space-2) 0;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--input);
}

.copy-box code {
  background: transparent;
  padding: 0;
  flex: 1;
  min-width: 0;
}

.empty-state {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-2) 0;
}

.empty-state .hint {
  margin: 0;
}

.account-meta {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--muted);
  margin-bottom: var(--space-3);
}

.account-meta p {
  margin: 0;
}

.outlook-note {
  margin-top: var(--space-3);
}

#advanced {
  margin-top: var(--space-4);
  padding-top: var(--space-3);
  border-top: 1px solid var(--border-subtle);
}

/* Narrow screen <= 760px */
@media (max-width: 760px) {
  .app-shell {
    flex-direction: column;
  }

  .sidebar {
    width: 100%;
    min-height: 0;
    border-right: 0;
    border-bottom: 1px solid var(--border);
  }

  .sidebar-inner {
    position: static;
    max-height: none;
    overflow: visible;
    padding: var(--space-3) var(--space-4);
    gap: var(--space-3);
  }

  .sidebar-top {
    padding: 0;
  }

  button.nav-toggle,
  .nav-toggle {
    display: inline-flex;
  }

  .sidebar-nav.is-collapsed {
    display: none;
  }

  .content-wrap {
    padding: var(--space-5) var(--space-4) 40px;
  }

  .page-header {
    flex-wrap: wrap;
  }

  .segmented {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  table,
  tbody {
    display: block;
    width: 100%;
  }

  thead {
    display: none;
  }

  tbody tr {
    display: block;
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    background: var(--secondary);
    padding: 10px 12px;
    margin-bottom: var(--space-3);
  }

  tbody tr:last-child {
    margin-bottom: 0;
  }

  tbody td {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: var(--space-3);
    padding: 6px 0;
    border-bottom: 1px solid var(--border-subtle);
    text-align: right;
  }

  tbody td:last-child {
    border-bottom: 0;
  }

  tbody td[data-label]::before {
    content: attr(data-label);
    color: var(--muted-foreground);
    font-size: 12px;
    font-weight: 500;
    text-align: left;
    flex-shrink: 0;
  }

  tbody td.actions {
    justify-content: flex-end;
    padding-top: 10px;
  }

  tbody td.actions::before {
    margin-right: auto;
  }

  .cell-stack {
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    text-align: right;
    min-width: 0;
  }

  .cell-stack .hint {
    margin-top: 2px;
    font-size: 12px;
  }

  tbody td.empty-cell {
    display: block;
    text-align: left;
    border-bottom: 0;
  }

  tbody td.empty-cell::before {
    display: none;
  }
}
"""

THEME_JS = """
(function () {
  document.querySelectorAll("details[data-nav-group]").forEach(function (el) {
    var key = "inkpost.nav." + el.getAttribute("data-nav-group");
    try {
      var saved = localStorage.getItem(key);
      if (saved === "0") el.open = false;
      else if (saved === "1") el.open = true;
    } catch (_e) {}
    el.addEventListener("toggle", function () {
      try {
        localStorage.setItem(key, el.open ? "1" : "0");
      } catch (_e) {}
    });
  });

  var toggle = document.getElementById("nav-toggle");
  var nav = document.getElementById("sidebar-nav");
  if (toggle && nav) {
    if (window.matchMedia && window.matchMedia("(max-width: 760px)").matches) {
      nav.classList.add("is-collapsed");
      toggle.setAttribute("aria-expanded", "false");
    }
    toggle.addEventListener("click", function () {
      var collapsed = nav.classList.toggle("is-collapsed");
      toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
  }

  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var box = btn.closest(".copy-box");
      var code = box ? box.querySelector("code") : null;
      if (!code) return;
      var text = code.textContent || "";
      function selectText() {
        try {
          var range = document.createRange();
          range.selectNodeContents(code);
          var sel = window.getSelection();
          if (sel) {
            sel.removeAllRanges();
            sel.addRange(range);
          }
        } catch (_e) {}
      }
      function markCopied() {
        btn.textContent = "已复制";
        setTimeout(function () {
          btn.textContent = "复制";
        }, 1600);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(markCopied, selectText);
      } else {
        selectText();
      }
    });
  });
})();
"""


def _brand_html(*, linked: bool = True) -> str:
    inner = (
        f'<span class="brand-mark">{LOGO_SVG}</span>'
        '<span class="brand-text">'
        '<span class="brand-title">Inkpost</span>'
        '<span class="brand-sub">邮箱控制台</span>'
        "</span>"
    )
    if linked:
        return f'<a class="brand" href="/">{inner}</a>'
    return f'<div class="brand">{inner}</div>'


def _nav_link(href: str, label: str, *, active: bool) -> str:
    cls = "nav-link is-active" if active else "nav-link"
    current = ' aria-current="page"' if active else ""
    return f'<a class="{cls}" href="{esc(href)}"{current}>{esc(label)}</a>'


def _sidebar(*, csrf: str, active: str, oauth_enabled: bool) -> str:
    oauth_item = (
        _nav_link("/oauth-clients", "已授权的客户端", active=active == "oauth-clients")
        if oauth_enabled
        else ""
    )
    return f"""
    <aside class="sidebar">
      <div class="sidebar-inner">
        <div class="sidebar-top">
          {_brand_html(linked=True)}
          <button type="button" class="button secondary small nav-toggle"
            id="nav-toggle" aria-expanded="true" aria-controls="sidebar-nav">菜单</button>
        </div>
        <nav class="sidebar-nav" id="sidebar-nav" aria-label="主导航">
          <details class="nav-group" data-nav-group="mail" open>
            <summary><span>邮箱</span>{CHEVRON_SVG}</summary>
            <div class="nav-items">
              {_nav_link("/", "邮箱账号", active=active == "accounts")}
              {_nav_link("/accounts/new", "添加账号", active=active == "accounts-new")}
            </div>
          </details>
          <details class="nav-group" data-nav-group="ai" open>
            <summary><span>连接 AI</span>{CHEVRON_SVG}</summary>
            <div class="nav-items">
              {_nav_link("/tokens", "访问令牌", active=active == "tokens")}
              {oauth_item}
            </div>
          </details>
          <details class="nav-group" data-nav-group="system" open>
            <summary><span>系统</span>{CHEVRON_SVG}</summary>
            <div class="nav-items">
              <form method="post" action="/logout" class="nav-logout">
                <input type='hidden' name='csrf' value='{esc(csrf)}'>
                <button type="submit" class="nav-link">退出登录</button>
              </form>
            </div>
          </details>
        </nav>
      </div>
    </aside>
    """


def page_shell(
    title: str,
    body: str,
    *,
    csrf: str,
    active: str = "",
    oauth_enabled: bool = False,
) -> str:
    """Logged-in console layout with collapsible frosted-glass sidebar."""
    sidebar = _sidebar(csrf=csrf, active=active, oauth_enabled=oauth_enabled)
    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{esc(title)} · Inkpost</title>
<style>{THEME_CSS}</style>
</head>
<body>
<div class="app-shell">
  {sidebar}
  <div class="content-wrap">
    <main class="content">
      {body}
    </main>
  </div>
</div>
<script>{THEME_JS}</script>
</body>
</html>
"""


def card_shell(
    title: str,
    body: str,
    *,
    linked_brand: bool = False,
    extra_head: str = "",
    include_script: bool = False,
) -> str:
    """Centered frosted-glass card layout for auth, confirmation, and OAuth consent pages."""
    script = f"<script>{THEME_JS}</script>" if include_script else ""
    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
{extra_head}<title>{esc(title)} · Inkpost</title>
<style>{THEME_CSS}</style>
</head>
<body>
<div class="card-shell">
  {_brand_html(linked=linked_brand)}
  <main class="auth-card">
    {body}
  </main>
</div>
{script}</body>
</html>
"""
