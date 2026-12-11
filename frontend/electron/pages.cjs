// What the window shows while the backend, which serves the real page, isn't there.
const RETRY_URL = "http://retry.aurigasql.invalid/";

const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);

const page = (body) => `data:text/html;charset=utf-8,${encodeURIComponent(`<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>AurigaSQL</title>
    <style>
      html, body { height: 100%; margin: 0; }
      body {
        align-items: center; background: #f7f4ee; color: #17211f; display: flex; justify-content: center;
        font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
      }
      .wrap { max-width: 620px; padding: 28px; text-align: center; }
      .brand { font-size: 42px; font-weight: 760; margin-bottom: 14px; }
      .brand span { color: #0f8278; }
      .sub { color: #687671; font-size: 17px; line-height: 1.55; }
      .path { font-size: 12px; margin-top: 24px; overflow-wrap: anywhere; user-select: text; }
      a { background: #0f8278; border-radius: 12px; color: #fff; display: inline-block; font-size: 15px;
          margin-top: 22px; padding: 9px 20px; text-decoration: none; }
    </style>
  </head>
  <body><div class="wrap"><div class="brand"><span>Auriga</span>SQL</div>${body}</div></body>
</html>`)}`;

const loadingPage = (message = "Starting AurigaSQL…") => page(`<div class="sub">${escapeHtml(message)}</div>`);

const errorPage = (error, logPath) => page(`
  <div class="sub">AurigaSQL couldn't start. Try again, or restart your computer if it keeps happening.</div>
  <a href="${RETRY_URL}">Try again</a>
  <div class="sub path">Details: ${escapeHtml(error?.message || error)}<br />Log: ${escapeHtml(logPath)}</div>`);

module.exports = { RETRY_URL, loadingPage, errorPage };
