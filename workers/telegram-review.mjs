const issuer = "https://token.actions.githubusercontent.com";
const audience = "ys-growth-telegram-review";
const repo = "paslinkin-glitch/yoursanctuary-growth-bot";
const refs = new Set(["refs/heads/main", "refs/heads/growth/telegram-webhook-fix-001"]);
const encoder = new TextEncoder();
const allowedKinds = new Set(["ref", "draft", "test"]);
// Public GitHub signer keys used only when initial provisioning cannot reach JWKS.
const bootstrapKeys = [{"kid":"cc413527-173f-5a05-976e-9c52b1d7b431","kty":"RSA","alg":"RS256","n":"w4M936N3ZxNaEblcUoBm-xu0-V9JxNx5S7TmF0M3SBK-2bmDyAeDdeIOTcIVZHG-ZX9N9W0u1yWafgWewHrsz66BkxXq3bscvQUTAw7W3s6TEeYY7o9shPkFfOiU3x_KYgOo06SpiFdymwJflRs9cnbaU88i5fZJmUepUHVllP2tpPWTi-7UA3AdP3cdcCs5bnFfTRKzH2W0xqKsY_jIG95aQJRBDpbiesefjuyxcQnOv88j9tCKWzHpJzRKYjAUM6OPgN4HYnaSWrPJj1v41eEkFM1kORuj-GSH2qMVD02VklcqaerhQHIqM-RjeHsN7G05YtwYzomE5G-fZuwgvQ","e":"AQAB"},{"kid":"38826b17-6a30-5f9b-b169-8beb8202f723","kty":"RSA","alg":"RS256","n":"5Manmy-zwsk3wEftXNdKFZec4rSWENW4jTGevlvAcU9z3bgLBogQVvqYLtu9baVm2B3rfe5onadobq8po5UakJ0YsTiiEfXWdST7YI2Sdkvv-hOYMcZKYZ4dFvuSO1vQ2DgEkw_OZNiYI1S518MWEcNxnPU5u67zkawAGsLlmXNbOylgVfBRJrG8gj6scr-sBs4LaCa3kg5IuaCHe1pB-nSYHovGV_z0egE83C098FfwO1dNZBWeo4Obhb5Z-ZYFLJcZfngMY0zJnCVNmpHQWOgxfGikh3cwi4MYrFrbB4NTlxbrQ3bL-rGKR5X318veyDlo8Dyz2KWMobT4wB9U1Q","e":"AQAB"},{"kid":"38E9B30B3A023A1B72309921A69A42FCC496C42C","kty":"RSA","alg":"RS256","n":"tEq2Fp9HcdT5MwMsB_UTm8j_woJJLi3sA-y0RX2tioTm581seyfvOH6lJ5JmHVtS-_fb8B2tRT1pznHQSNq14PsJdu9bp5egbWmIz-5RvhqoM-oKem_MJENCNFuqXijRLT47FRdfH3inqde1vJlA_JJHCqYMKIpHH7kqNFYcCpwr0vk80Hc2rTyL0uBXI7NqBZbtUgNoyucWO5O7QQrPNOmlr-GI8aFckFRfobCaCOiH9qW02FtkV74fwBGVCNhNf3a1CK81-O8xEGimvVydI_pQA5B8QqVuQjY_ntOu555HdirA0hKkY6fsE9eZCMFmWDHZ2kSWLjhabxWxIzSzXQ","e":"AQAB"},{"kid":"4F3E9AD8C9A6F5EB3173006F4FA630E28F43DCE9","kty":"RSA","alg":"RS256","n":"tGevqhkBGn8NB0dKxs8Ddxhn-xZPm55svcSlkJZEOwDOXDLl_0-iVOVKNJfcHHLHvMqa6zh2DDcpAWZi2FpeBAJupsrymqwzllxOODWKWoVIoaIjOO7h1JLiF9Knwuq-o6BPtKdwOT-bOrXRzChMtQsc5C1Auex-D0Z6loObBuK1Lkm0RK9ISQsLqBEwq8g0OOupI_shU1r2rT2G0nkZ0CvxVlQeUGShFi8Mdys2s5LPqBwjC4LKwjk8moWQV32KEccbTPKxnG_539DxRglHJgHPHisSVGsfZIUXi2chtXdQHZPdVve8ZRmknCykZtkJ6K87llSUXi7oyzhCIZdiUQ","e":"AQAB"}];
let jwks = [];
let keysExpire = 0;

function decodeBase64Url(value) {
  const normalized = value.replaceAll("-", "+").replaceAll("_", "/");
  return Uint8Array.from(atob(normalized.padEnd(Math.ceil(normalized.length / 4) * 4, "=")), c => c.charCodeAt(0));
}

function jsonPart(value) {
  return JSON.parse(new TextDecoder().decode(decodeBase64Url(value)));
}

function equals(left, right) {
  if (typeof left !== "string" || typeof right !== "string" || left.length !== right.length) return false;
  let difference = 0;
  for (let i = 0; i < left.length; i++) difference |= left.charCodeAt(i) ^ right.charCodeAt(i);
  return difference === 0;
}

async function trustedRunner(request, workflow="sanctuary-bot.yml", diagnose=()=>{}) {
  const jwt = request.headers.get("Authorization")?.match(/^Bearer ([A-Za-z0-9._-]{1,12000})$/)?.[1];
  const parts = jwt?.split(".");
  if (parts?.length !== 3) { diagnose("format"); return false; }
  try {
    const [header, claims] = parts.map((part, index) => index < 2 ? jsonPart(part) : null);
    const now = Math.floor(Date.now() / 1000);
    const workflowNames=Array.isArray(workflow)?workflow:[workflow];
    const authorizedWorkflow=workflowNames.find(name=>claims.workflow_ref===`${repo}/.github/workflows/${name}@${claims.ref}`);
    if (header.alg !== "RS256" || typeof header.kid !== "string" ||
        claims.iss !== issuer || claims.aud !== audience || claims.repository !== repo ||
        claims.repository_id !== "1472650090" || !refs.has(claims.ref) ||
        !authorizedWorkflow ||
        (authorizedWorkflow !== "sanctuary-bot.yml" && (claims.ref !== "refs/heads/main" || !["push","workflow_dispatch"].includes(claims.event_name))) ||
        !["push", "schedule", "workflow_dispatch"].includes(claims.event_name) ||
        !Number.isInteger(claims.exp) || claims.exp <= now ||
        !Number.isInteger(claims.nbf) || claims.nbf > now + 30) { diagnose("scope-or-time"); return false; }
    if (Date.now() >= keysExpire || !jwks.some(key => key.kid === header.kid)) {
      try {
        const response = await fetch(`${issuer}/.well-known/jwks`, { redirect: "error" });
        if (!response.ok) throw new Error("GitHub JWKS unavailable");
        jwks = (await response.json()).keys;
        keysExpire = Date.now() + 300_000;
      } catch {
        jwks = bootstrapKeys;
        keysExpire = Date.now() + 60_000;
      }
    }
    const key = jwks.find(entry => entry.kid === header.kid && entry.kty === "RSA");
    if (!key) { diagnose("signer-unavailable"); return false; }
    const imported = await crypto.subtle.importKey(
      "jwk", key, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]
    );
    const verified = await crypto.subtle.verify(
      "RSASSA-PKCS1-v1_5", imported, decodeBase64Url(parts[2]), encoder.encode(parts.slice(0, 2).join("."))
    );
    if (!verified) diagnose("signature-invalid");
    return verified;
  } catch {
    diagnose("verification-error");
    return false;
  }
}

function validItem(kind, item) {
  return allowedKinds.has(kind) && typeof item === "string" && /^[A-Za-z0-9_.-]{1,48}$/.test(item);
}

function response(value, status = 200) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store" } });
}

function answer(callback, text) {
  return response({ method: "answerCallbackQuery", callback_query_id: callback.id, text, show_alert: true });
}

async function handleOwnerControl(raw,update,db,reply,response) {
 const stop=/^(?:\/stop(?:@\w+)?|стоп)$/iu.test(raw),resume=/^(?:\/resume(?:@\w+)?|возобнови)$/iu.test(raw);
 if(!stop&&!resume)return null;
 const date=update.message?.date,id=update.update_id;
 if(!Number.isSafeInteger(date)||date<=0||!Number.isSafeInteger(id))return response({ok:true});
 const o=await db.prepare("UPDATE agent_control SET paused=?,last_event_at=?,last_update_id=? WHERE id=1 AND (last_event_at<? OR (last_event_at=? AND last_update_id<?)) RETURNING paused").bind(stop?1:0,date,id,date,date,id).first();
 if(!o)return response({ok:true});
 return reply(stop?"Агент на паузе. Новые поручения не будут исполняться.":"Разрешение на обработку сохранено. Поручения выполняются при включенном часовом обработчике.");
}

async function telegram(request, db) {
  const config = await db.prepare("SELECT admin, secret FROM webhook_config WHERE id=1").first();
  if (!config || !equals(request.headers.get("X-Telegram-Bot-Api-Secret-Token"), config.secret)) {
    return response({ ok: false }, 403);
  }
  const update = await request.json();
  const incoming = update.message;
  if (incoming) {
    const chat = incoming.chat;
    if (String(incoming.from?.id) !== config.admin || String(chat?.id) !== config.admin ||
        chat?.type !== "private" || incoming.from?.is_bot || !Number.isSafeInteger(update.update_id)) {
      return response({ ok: true });
    }
    const reply = text => response({ method: "sendMessage", chat_id: config.admin, text, disable_web_page_preview: true });
    const raw = typeof incoming.text === "string" ? incoming.text.trim() : "";
    const control = await handleOwnerControl(raw, update, db, reply, response);
    if (control) return control;
    if (/^\/(?:start|help)(?:@\w+)?$/i.test(raw)) {
      return reply("Твое пространство. Напишите поручение обычным текстом. /status — очередь, /stop — пауза, /resume — разрешить обработку. Не отправляйте пароли и ключи.");
    }
    if (/^(?:\/status(?:@\w+)?|статус)$/iu.test(raw)) {
      const controlState = await db.prepare("SELECT paused FROM agent_control WHERE id=1").first();
      const counts = await db.prepare("SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY status").all();
      const n = Object.fromEntries(counts.results.map(row => [row.status, row.n]));
      return reply((controlState?.paused===0 ? "Обработка разрешена. " : "Пауза. ") + "Очередь: ожидают " + (n.queued || 0) + ", подготовлены " + (n.drafted || 0) + ", доставлены " + (n.delivered || 0) + ", требуют внимания " + (n.blocked || 0) + ".");
    }
    if (!raw) return reply("Пока принимаю только текстовые поручения.");
    const prompt = raw.replace(/^\/task(?:@\w+)?\s+/i, "").trim();
    if (prompt.startsWith("/") || prompt.length > 1500 || !prompt) {
      return reply("Напишите задание обычным текстом (до 1500 символов). /help — справка.");
    }
    const task = await db.prepare(
      "INSERT INTO agent_tasks(update_id,prompt,status) VALUES(?,?,'queued') ON CONFLICT(update_id) DO NOTHING RETURNING update_id"
    ).bind(update.update_id, prompt).first();
    if (!task) return response({ ok: true });
    return reply("Поручение №" + task.update_id + " принято. Результат поступит в личный чат после обработки ChatGPT. Публикация только по явной команде «Опубликуй».");
  }
  const callback = update.callback_query;
  if (typeof callback?.id !== "string") return response({ ok: true });
  const chat = callback.message?.chat;
  if (String(callback.from?.id) !== config.admin || String(chat?.id) !== config.admin || chat?.type !== "private") {
    return answer(callback, "Действие доступно администратору в личном чате.");
  }
  const [kind, choice, item, extra] = String(callback.data || "").split(":");
  if (extra !== undefined || !validItem(kind, item) || !["yes", "no"].includes(choice) ||
      !Number.isSafeInteger(update.update_id)) {
    return answer(callback, "Действие недоступно.");
  }
  const changed = await db.prepare(
    "UPDATE review_items SET choice=?, update_id=? WHERE kind=? AND item=? AND choice IS NULL " +
    "AND NOT EXISTS (SELECT 1 FROM review_items WHERE update_id=?) RETURNING choice"
  ).bind(choice, update.update_id, kind, item, update.update_id).first();
  if (changed) return answer(callback, choice === "yes" ? "Утверждено. Решение сохранено." : "Отклонено. Решение сохранено.");
  const previous = await db.prepare("SELECT choice FROM review_items WHERE kind=? AND item=?").bind(kind, item).first();
  if (!previous?.choice) return answer(callback, "Карточка недоступна.");
  return answer(callback, previous.choice === "yes" ? "Карточка уже утверждена." : "Карточка уже отклонена.");
}

async function runner(request, db, path) {
  const config = await db.prepare("SELECT bridge_key FROM webhook_config WHERE id=1").first();
  const authorized = config
    ? equals(request.headers.get("X-Review-Key"), config.bridge_key)
    : path === "/internal/configure" && await trustedRunner(request);
  if (!authorized) return response({ ok: false }, 403);
  if (path === "/internal/pending" && request.method === "GET") {
    const batch = await db.prepare(
      "SELECT kind, item, choice, update_id FROM review_items WHERE choice IS NOT NULL AND synced=0 " +
      "ORDER BY update_id LIMIT 100"
    ).all();
    return response({ decisions: batch.results });
  }
  if (request.method !== "POST") return response({ ok: false }, 405);
  const body = await request.json();
  if (path === "/internal/configure") {
    if (!/^[1-9][0-9]{0,15}$/.test(body.admin) || !/^[0-9a-f]{64}$/.test(body.secret) || !/^[0-9a-f]{64}$/.test(body.bridge_key)) {
      return response({ ok: false }, 400);
    }
    await db.prepare("INSERT INTO webhook_config(id, admin, secret, bridge_key) VALUES(1,?,?,?) ON CONFLICT(id) DO NOTHING")
      .bind(body.admin, body.secret, body.bridge_key).run();
    const config = await db.prepare("SELECT admin, secret, bridge_key FROM webhook_config WHERE id=1").first();
    if (!equals(config.admin, body.admin) || !equals(config.secret, body.secret) || !equals(config.bridge_key, body.bridge_key)) return response({ ok: false }, 409);
  } else if (path === "/internal/register") {
    if (!Array.isArray(body.items) || body.items.length > 100 || !body.items.every(x => validItem(x.kind, x.item))) {
      return response({ ok: false }, 400);
    }
    if (body.items.length) await db.batch(body.items.map(({kind, item}) =>
      db.prepare("INSERT OR IGNORE INTO review_items(kind, item) VALUES(?,?)").bind(kind, item)));
  } else if (path === "/internal/ack") {
    if (!Array.isArray(body.updates) || body.updates.length > 100 || !body.updates.every(Number.isSafeInteger)) {
      return response({ ok: false }, 400);
    }
    if (body.updates.length) await db.batch(body.updates.map(update =>
      db.prepare("UPDATE review_items SET synced=1 WHERE update_id=?").bind(update)));
  } else {
    return response({ ok: false }, 404);
  }
  return response({ ok: true });
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    try {
      if (pathname === "/health" && request.method === "GET") {
        await env.REVIEWS.prepare("SELECT 1 FROM review_items LIMIT 1").first();
        await env.REVIEWS.prepare("SELECT 1 FROM agent_tasks LIMIT 1").first();
        return response({ ok: true, agent_queue: true });
      }
      if (pathname === "/telegram" && request.method === "POST") return await telegram(request, env.REVIEWS);
      if (pathname === "/internal/agent-pause" && request.method === "GET") {
        let stage="denied";
        if (!(await trustedRunner(request,["chatgpt-text-inbox.yml","agent-regulation-check.yml"],reason=>{stage=reason;}))) {
          // Fixed diagnostic categories only, never claim values, tokens, or secrets.
          const denied=response({ok:false},403);
          denied.headers.set("X-YS-Auth-Stage",stage);
          return denied;
        }
        const control = await env.REVIEWS.prepare("SELECT paused FROM agent_control WHERE id=1").first();
        if (!control || ![0,1].includes(control.paused)) return response({ok:false},503);
        return response({ok:true,paused:control.paused});
      }
      if (pathname.startsWith("/internal/")) return await runner(request, env.REVIEWS, pathname);
      return response({ ok: false }, 404);
    } catch {
      return response({ ok: false }, 503);
    }
  }
};
