// Счётчик активных установок Claude Guard.
// Принимает раз в сутки {id, v}: случайный ID установки и версию. IP-адрес и прочее не сохраняется.
// /stats — сводка для автора, закрыта паролем (секрет STATS_KEY).

const ID = /^[0-9a-f]{32}$/;
const VER = /^\d{1,3}\.\d{1,3}\.\d{1,3}$/;

export default {
  async fetch(req, env) {
    const { pathname } = new URL(req.url);
    if (req.method === "POST" && pathname === "/ping") return ping(req, env);
    if (req.method === "GET" && pathname === "/stats") return stats(req, env);
    return new Response("not found", { status: 404 });
  },
};

async function ping(req, env) {
  if (Number(req.headers.get("content-length") || 0) > 256) return new Response("too big", { status: 413 });
  let d;
  try {
    d = await req.json();
  } catch {
    return new Response("bad json", { status: 400 });
  }
  if (!ID.test(String(d?.id)) || !VER.test(String(d?.v))) return new Response("bad data", { status: 400 });
  const day = new Date().toISOString().slice(0, 10);
  await env.DB.prepare("INSERT OR REPLACE INTO pings (day, id, v) VALUES (?, ?, ?)").bind(day, d.id, d.v).run();
  return new Response(null, { status: 204 });
}

function authorized(req, env) {
  // браузер сам спросит логин и пароль: логин любой, пароль — STATS_KEY
  const h = req.headers.get("Authorization") || "";
  if (!env.STATS_KEY || !h.startsWith("Basic ")) return false;
  let pair = "";
  try {
    pair = atob(h.slice(6));
  } catch {
    return false;
  }
  return pair.slice(pair.indexOf(":") + 1) === env.STATS_KEY;
}

async function stats(req, env) {
  if (!authorized(req, env)) {
    return new Response("auth required", {
      status: 401,
      headers: { "WWW-Authenticate": 'Basic realm="Claude Guard stats", charset="UTF-8"' },
    });
  }
  const uniq = (days) =>
    env.DB.prepare("SELECT COUNT(DISTINCT id) AS n FROM pings WHERE day >= date('now', ?)")
      .bind(`-${days - 1} days`)
      .first("n");
  const [today, week, month, total, versions, daily] = await Promise.all([
    uniq(1),
    uniq(7),
    uniq(30),
    env.DB.prepare("SELECT COUNT(DISTINCT id) AS n FROM pings").first("n"),
    env.DB.prepare(
      "SELECT v, COUNT(DISTINCT id) AS n FROM pings WHERE day >= date('now', '-6 days') GROUP BY v ORDER BY n DESC",
    ).all(),
    env.DB.prepare(
      "SELECT day, COUNT(*) AS n FROM pings WHERE day >= date('now', '-29 days') GROUP BY day ORDER BY day DESC",
    ).all(),
  ]);
  const rows = (list, a, b) => list.results.map((r) => `<tr><td>${r[a]}</td><td>${r[b]}</td></tr>`).join("");
  const html = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Claude Guard — статистика</title>
<style>
body{background:#111114;color:#e8e8ec;font:15px/1.5 Consolas,monospace;margin:0;padding:24px 16px;max-width:560px}
h1{font-size:18px;letter-spacing:4px;margin:0 0 20px}h2{font-size:12px;color:#8a8a94;letter-spacing:3px;margin:28px 0 8px}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}.tile{background:#1c1c21;border:1px solid #2c2c33;padding:12px}
.tile b{display:block;font-size:26px}.tile span{color:#8a8a94;font-size:12px}
table{border-collapse:collapse;width:100%}td{border-bottom:1px solid #2c2c33;padding:6px 4px}td:last-child{text-align:right}
</style></head><body><h1>CLAUDE GUARD</h1>
<div class="grid">
<div class="tile"><b>${today}</b><span>сегодня (UTC)</span></div>
<div class="tile"><b>${week}</b><span>за 7 дней</span></div>
<div class="tile"><b>${month}</b><span>за 30 дней</span></div>
<div class="tile"><b>${total}</b><span>всего установок</span></div>
</div>
<h2>// ВЕРСИИ ЗА 7 ДНЕЙ</h2><table>${rows(versions, "v", "n")}</table>
<h2>// ПО ДНЯМ</h2><table>${rows(daily, "day", "n")}</table>
</body></html>`;
  return new Response(html, { headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
}
