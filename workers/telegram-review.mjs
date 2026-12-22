const issuer = "https://token.actions.githubusercontent.com";
const audience = "ys-growth-telegram-review";
const repo = "paslinkin-glitch/yoursanctuary-growth-bot";
const refs = new Set(["refs/heads/main", "refs/heads/growth/telegram-webhook-fix-001"]);
const encoder = new TextEncoder();
const allowedKinds = new Set(["ref", "draft", "test"]);
const taskStatuses = new Set(["queued", "drafted", "delivered", "blocked"]);
const draftKinds = new Set(["text", "photo", "video"]);
const instantWorkflows = ["instant-agent-run.yml", "chatgpt-text-inbox.yml", "agent-regulation-check.yml"];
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

function resolveGitHubRepo(env) {
  const candidate = typeof env?.GITHUB_REPO === "string" ? env.GITHUB_REPO.trim() : "";
  return /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(candidate) ? candidate : repo;
}

async function trustedRunner(request, workflow = "sanctuary-bot.yml", diagnose = () => {}, env = {}) {
  const jwt = request.headers.get("Authorization")?.match(/^Bearer ([A-Za-z0-9._-]{1,12000})$/)?.[1];
  const parts = jwt?.split(".");
  if (parts?.length !== 3) { diagnose("format"); return false; }
  try {
    const [header, claims] = parts.map((part, index) => index < 2 ? jsonPart(part) : null);
    const now = Math.floor(Date.now() / 1000);
    const targetRepo = resolveGitHubRepo(env);
    const workflowNames = Array.isArray(workflow) ? workflow : [workflow];
    const authorizedWorkflow = workflowNames.find(name => claims.workflow_ref === `${targetRepo}/.github/workflows/${name}@${claims.ref}`);
    const allowedEvents = authorizedWorkflow === "instant-agent-run.yml"
      ? ["push", "workflow_dispatch", "repository_dispatch"]
      : authorizedWorkflow === "sanctuary-bot.yml"
        ? ["push", "schedule", "workflow_dispatch"]
        : ["push", "workflow_dispatch"];
    const repoIdMatch = targetRepo !== repo || claims.repository_id === "1472650090";
    if (header.alg !== "RS256" || typeof header.kid !== "string" ||
        claims.iss !== issuer || claims.aud !== audience || claims.repository !== targetRepo ||
        !repoIdMatch || !refs.has(claims.ref) ||
        !authorizedWorkflow ||
        (authorizedWorkflow !== "sanctuary-bot.yml" && (claims.ref !== "refs/heads/main" || !allowedEvents.includes(claims.event_name))) ||
        !allowedEvents.includes(claims.event_name) ||
        !Number.isInteger(claims.exp) || claims.exp <= now ||
        !Number.isInteger(claims.nbf) || claims.nbf > now + 30) { diagnose("scope-or-time"); return false; }
    if (Date.now() >= keysExpire || !jwks.some(key => key.kid === header.kid)) {
      try {
        const response = await fetch(`${issuer}/.well-known/jwks`, { redirect: "manual" });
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

function validDraftId(item) {
  return typeof item === "string" && /^[A-Za-z0-9_.-]{1,64}$/.test(item);
}

function response(value, status = 200) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store" } });
}

function answer(callback, text) {
  return response({ method: "answerCallbackQuery", callback_query_id: callback.id, text, show_alert: true });
}

async function ensureExtendedSchema(db) {
  await db.prepare(
    "CREATE TABLE IF NOT EXISTS agent_drafts (" +
    "draft_id TEXT PRIMARY KEY, " +
    "task_update_id INTEGER, " +
    "kind TEXT NOT NULL CHECK(kind IN ('text','photo','video')), " +
    "caption TEXT NOT NULL DEFAULT '', " +
    "artifact_path TEXT, " +
    "admin_message_id INTEGER, " +
    "telegram_file_id TEXT, " +
    "status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','published','failed')), " +
    "published_message_id INTEGER, " +
    "created_at TEXT NOT NULL DEFAULT (datetime('now')), " +
    "updated_at TEXT NOT NULL DEFAULT (datetime('now'))" +
    ")"
  ).run();
  await db.prepare(
    "CREATE TABLE IF NOT EXISTS agent_publications (" +
    "draft_id TEXT PRIMARY KEY, " +
    "update_id INTEGER NOT NULL, " +
    "status TEXT NOT NULL DEFAULT 'requested' CHECK(status IN ('requested','published','failed')), " +
    "channel_message_id INTEGER, " +
    "requested_at TEXT NOT NULL DEFAULT (datetime('now')), " +
    "updated_at TEXT NOT NULL DEFAULT (datetime('now'))" +
    ")"
  ).run();
}

async function triggerGitHubDispatch(env, payload) {
  const token = typeof env?.GITHUB_DISPATCH_TOKEN === "string" ? env.GITHUB_DISPATCH_TOKEN.trim() : "";
  if (!token) {
    return { ok: false, skipped: true, reason: "missing_token" };
  }
  const targetRepo = resolveGitHubRepo(env);
  try {
    const res = await fetch(`https://api.github.com/repos/${targetRepo}/dispatches`, {
      method: "POST",
      headers: {
        "Accept": "application/vnd.github+json",
        "Authorization": `Bearer ${token}`,
        "Content-Type": "application/json",
        "User-Agent": "YoursanctuaryGrowthWorker/2.0",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({
        event_type: "telegram_command",
        client_payload: payload,
      }),
      signal: AbortSignal.timeout(4500),
    });
    if (res.status === 204 || res.ok) {
      return { ok: true, status: res.status };
    }
    return { ok: false, status: res.status, reason: `github_http_${res.status}` };
  } catch {
    return { ok: false, reason: "network_error" };
  }
}

async function isAgentPaused(db) {
  try {
    const controlState = await db.prepare("SELECT paused FROM agent_control WHERE id=1").first();
    return controlState?.paused === 1;
  } catch {
    return false;
  }
}

async function handleOwnerControl(raw, update, db, reply, responseFn) {
  const stop = /^(?:\/stop(?:@\w+)?|стоп)$/iu.test(raw), resume = /^(?:\/resume(?:@\w+)?|возобнови)$/iu.test(raw);
  if (!stop && !resume) return null;
  const date = update.message?.date, id = update.update_id;
  if (!Number.isSafeInteger(date) || date <= 0 || !Number.isSafeInteger(id)) return responseFn({ ok: true });
  const o = await db.prepare(
    "UPDATE agent_control SET paused=?,last_event_at=?,last_update_id=? WHERE id=1 AND (last_event_at<? OR (last_event_at=? AND last_update_id<?)) RETURNING paused"
  ).bind(stop ? 1 : 0, date, id, date, date, id).first();
  if (!o) return responseFn({ ok: true });
  return reply(
    stop
      ? "Агент на паузе. Новые поручения не будут запускаться."
      : "Обработка разрешена. Новые поручения запускаются сразу по команде."
  );
}

async function telegram(request, db, env = {}) {
  const workerUrl = new URL(request.url).origin;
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
      return reply(
        "Твое пространство. Напишите поручение обычным текстом — агент запустится сразу.\n" +
        "/status — очередь задач, /publish — опубликовать утверждённый материал, /stop — пауза, /resume — возобновить."
      );
    }
    if (/^(?:\/status(?:@\w+)?|статус)$/iu.test(raw)) {
      const controlState = await db.prepare("SELECT paused FROM agent_control WHERE id=1").first();
      const counts = await db.prepare("SELECT status, COUNT(*) AS n FROM agent_tasks GROUP BY status").all();
      const n = Object.fromEntries(counts.results.map(row => [row.status, row.n]));
      return reply(
        (controlState?.paused === 0 ? "Обработка разрешена. " : "Пауза. ") +
        "Очередь: ожидают " + (n.queued || 0) +
        ", подготовлены " + (n.drafted || 0) +
        ", доставлены " + (n.delivered || 0) +
        ", не выполнены " + (n.blocked || 0) + "."
      );
    }
    const publishMatch = raw.match(/^\/publish(?:@\w+)?(?:\s+([A-Za-z0-9_.-]{1,64}))?$/iu);
    if (publishMatch) {
      if (await isAgentPaused(db)) {
        return reply("Агент на паузе. Отправьте /resume перед публикацией.");
      }
      await ensureExtendedSchema(db);
      let draftId = publishMatch[1] || "";
      if (!draftId) {
        const latest = await db.prepare(
          "SELECT draft_id FROM agent_drafts WHERE status IN ('approved','pending') ORDER BY CASE status WHEN 'approved' THEN 0 ELSE 1 END, created_at DESC LIMIT 1"
        ).first();
        draftId = latest?.draft_id || "latest";
      }
      const dispatch = await triggerGitHubDispatch(env, {
        action: "publish",
        draft_id: draftId,
        update_id: update.update_id,
        requested_by: "command",
        worker_url: workerUrl,
      });
      if (dispatch.ok) {
        return reply("Команда публикации запущена (" + (draftId === "latest" ? "последний черновик" : draftId) + ").");
      }
      return reply("Команда /publish принята. Для автозапуска задайте GITHUB_DISPATCH_TOKEN в настройках воркера.");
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
    if (await isAgentPaused(db)) {
      return reply("Поручение №" + task.update_id + " добавлено в очередь, но агент на паузе. Отправьте /resume для запуска.");
    }
    const dispatch = await triggerGitHubDispatch(env, {
      action: "telegram_task",
      update_id: task.update_id,
      prompt,
      created_at: new Date().toISOString(),
      worker_url: workerUrl,
    });
    if (dispatch.ok) {
      return reply("Поручение №" + task.update_id + " принято и сразу запущено. Результат придёт в этот чат. Публикация — только по кнопке «Опубликовать» или /publish.");
    }
    if (dispatch.reason === "missing_token") {
      return reply("Поручение №" + task.update_id + " принято в очередь. Для мгновенного запуска добавьте GITHUB_DISPATCH_TOKEN в настройки воркера.");
    }
    return reply("Поручение №" + task.update_id + " принято в очередь, но мгновенный запуск вернул ошибку (" + dispatch.reason + ").");
  }
  const callback = update.callback_query;
  if (typeof callback?.id !== "string") return response({ ok: true });
  const chat = callback.message?.chat;
  if (String(callback.from?.id) !== config.admin || String(chat?.id) !== config.admin || chat?.type !== "private") {
    return answer(callback, "Действие доступно администратору в личном чате.");
  }
  const [kind, choice, item, extra] = String(callback.data || "").split(":");
  if (kind === "moment") {
    if (extra !== undefined || !["yes", "no"].includes(choice) || !validMomentId(item) || !Number.isSafeInteger(update.update_id)) {
      return answer(callback, "Действие недоступно.");
    }
    return await handleMomentDecision(callback, choice, item, db, env, config.admin);
  }
  if (kind === "publish" && choice === "go" && extra === undefined && validDraftId(item) && Number.isSafeInteger(update.update_id)) {
    if (await isAgentPaused(db)) {
      return answer(callback, "Агент на паузе. Сначала отправьте /resume.");
    }
    await ensureExtendedSchema(db);
    const inserted = await db.prepare(
      "INSERT INTO agent_publications(draft_id,update_id,status) VALUES(?,?,'requested') ON CONFLICT(draft_id) DO NOTHING RETURNING draft_id"
    ).bind(item, update.update_id).first();
    if (!inserted) {
      const existing = await db.prepare("SELECT status FROM agent_publications WHERE draft_id=?").bind(item).first();
      if (existing?.status === "published") {
        return answer(callback, "Этот материал уже опубликован в канале.");
      }
      if (existing?.status === "requested") {
        return answer(callback, "Публикация уже запущена.");
      }
      await db.prepare(
        "UPDATE agent_publications SET status='requested', update_id=?, updated_at=datetime('now') WHERE draft_id=?"
      ).bind(update.update_id, item).run();
    }
    const dispatch = await triggerGitHubDispatch(env, {
      action: "publish",
      draft_id: item,
      update_id: update.update_id,
      callback_message_id: callback.message?.message_id || null,
      requested_by: "button",
      worker_url: workerUrl,
    });
    if (!dispatch.ok) {
      await db.prepare("UPDATE agent_publications SET status='failed', updated_at=datetime('now') WHERE draft_id=?").bind(item).run();
      return answer(callback, dispatch.reason === "missing_token"
        ? "Не задан GITHUB_DISPATCH_TOKEN в настройках воркера."
        : "Не удалось запустить публикацию (" + dispatch.reason + ").");
    }
    return answer(callback, "Публикация в канал запущена.");
  }
  if (extra !== undefined || !validItem(kind, item) || !["yes", "no"].includes(choice) ||
      !Number.isSafeInteger(update.update_id)) {
    return answer(callback, "Действие недоступно.");
  }
  const changed = await db.prepare(
    "UPDATE review_items SET choice=?, update_id=? WHERE kind=? AND item=? AND choice IS NULL " +
    "AND NOT EXISTS (SELECT 1 FROM review_items WHERE update_id=?) RETURNING choice"
  ).bind(choice, update.update_id, kind, item, update.update_id).first();
  if (changed) {
    if (kind === "draft") {
      try {
        await ensureExtendedSchema(db);
        await db.prepare(
          "UPDATE agent_drafts SET status=?, updated_at=datetime('now') WHERE draft_id=?"
        ).bind(choice === "yes" ? "approved" : "rejected", item).run();
      } catch {
        // Optional sync when agent_drafts is empty.
      }
      if (choice === "no" && !(await isAgentPaused(db))) {
        const dispatch = await triggerGitHubDispatch(env, {
          action: "revise",
          draft_id: item,
          update_id: update.update_id,
          callback_message_id: callback.message?.message_id || null,
          worker_url: workerUrl,
        });
        if (dispatch.ok) {
          return answer(callback, "Отклонено. Переделка запущена сразу.");
        }
      }
      if (choice === "yes") {
        return answer(callback, "Утверждено. Нажмите «Опубликовать» или отправьте /publish.");
      }
    }
    return answer(callback, choice === "yes" ? "Утверждено. Решение сохранено." : "Отклонено. Решение сохранено.");
  }
  const previous = await db.prepare("SELECT choice FROM review_items WHERE kind=? AND item=?").bind(kind, item).first();
  if (!previous?.choice) return answer(callback, "Карточка недоступна.");
  return answer(callback, previous.choice === "yes" ? "Карточка уже утверждена." : "Карточка уже отклонена.");
}

async function runner(request, db, path, env = {}) {
  const config = await db.prepare("SELECT bridge_key FROM webhook_config WHERE id=1").first();
  const isInstantRoute = path.startsWith("/internal/tasks/") || path.startsWith("/internal/drafts/");
  let authorized = config ? equals(request.headers.get("X-Review-Key"), config.bridge_key) : false;
  if (!authorized && path === "/internal/configure" && !config) {
    authorized = await trustedRunner(request, "sanctuary-bot.yml", () => {}, env);
  }
  if (!authorized && isInstantRoute) {
    authorized = await trustedRunner(request, instantWorkflows, () => {}, env);
  }
  if (!authorized) return response({ ok: false }, 403);

  if (path === "/internal/pending" && request.method === "GET") {
    const batch = await db.prepare(
      "SELECT kind, item, choice, update_id FROM review_items WHERE choice IS NOT NULL AND synced=0 " +
      "ORDER BY update_id LIMIT 100"
    ).all();
    return response({ decisions: batch.results });
  }
  if (path === "/internal/tasks/pending" && request.method === "GET") {
    const control = await db.prepare("SELECT paused FROM agent_control WHERE id=1").first();
    const tasks = await db.prepare(
      "SELECT update_id, prompt, status, created_at FROM agent_tasks WHERE status='queued' ORDER BY created_at ASC, update_id ASC LIMIT 5"
    ).all();
    return response({ ok: true, paused: control?.paused ?? 0, tasks: tasks.results });
  }
  if (path === "/internal/drafts/get" && request.method === "GET") {
    await ensureExtendedSchema(db);
    const url = new URL(request.url);
    const draftId = (url.searchParams.get("draft_id") || "latest").trim();
    const draft = draftId === "latest" || !draftId
      ? await db.prepare(
          "SELECT * FROM agent_drafts WHERE status IN ('approved','pending') ORDER BY CASE status WHEN 'approved' THEN 0 ELSE 1 END, created_at DESC LIMIT 1"
        ).first()
      : await db.prepare("SELECT * FROM agent_drafts WHERE draft_id=?").bind(draftId).first();
    return response({ ok: true, draft: draft || null });
  }

  if (request.method !== "POST") return response({ ok: false }, 405);
  const body = await request.json();

  if (path === "/internal/configure") {
    if (!/^[1-9][0-9]{0,15}$/.test(body.admin) || !/^[0-9a-f]{64}$/.test(body.secret) || !/^[0-9a-f]{64}$/.test(body.bridge_key)) {
      return response({ ok: false }, 400);
    }
    await db.prepare("INSERT INTO webhook_config(id, admin, secret, bridge_key) VALUES(1,?,?,?) ON CONFLICT(id) DO NOTHING")
      .bind(body.admin, body.secret, body.bridge_key).run();
    const saved = await db.prepare("SELECT admin, secret, bridge_key FROM webhook_config WHERE id=1").first();
    if (!equals(saved.admin, body.admin) || !equals(saved.secret, body.secret) || !equals(saved.bridge_key, body.bridge_key)) return response({ ok: false }, 409);
  } else if (path === "/internal/register") {
    if (!Array.isArray(body.items) || body.items.length > 100 || !body.items.every(x => validItem(x.kind, x.item))) {
      return response({ ok: false }, 400);
    }
    if (body.items.length) await db.batch(body.items.map(({ kind, item }) =>
      db.prepare("INSERT OR IGNORE INTO review_items(kind, item) VALUES(?,?)").bind(kind, item)));
  } else if (path === "/internal/ack") {
    if (!Array.isArray(body.updates) || body.updates.length > 100 || !body.updates.every(Number.isSafeInteger)) {
      return response({ ok: false }, 400);
    }
    if (body.updates.length) await db.batch(body.updates.map(updateId =>
      db.prepare("UPDATE review_items SET synced=1 WHERE update_id=?").bind(updateId)));
  } else if (path === "/internal/tasks/claim") {
    if (!Number.isSafeInteger(body.update_id)) return response({ ok: false }, 400);
    const claimed = await db.prepare(
      "UPDATE agent_tasks SET status='drafted', updated_at=datetime('now') WHERE update_id=? AND status='queued' RETURNING update_id, prompt, status"
    ).bind(body.update_id).first();
    return response({ ok: true, claimed: Boolean(claimed), task: claimed || null });
  } else if (path === "/internal/tasks/finish") {
    if (!Number.isSafeInteger(body.update_id) || !taskStatuses.has(body.status)) {
      return response({ ok: false }, 400);
    }
    const resultPath = typeof body.result_path === "string" ? body.result_path.slice(0, 240) : null;
    const commitSha = typeof body.commit_sha === "string" ? body.commit_sha.slice(0, 64) : null;
    await db.prepare(
      "UPDATE agent_tasks SET status=?, result_path=COALESCE(?, result_path), commit_sha=COALESCE(?, commit_sha), updated_at=datetime('now') WHERE update_id=?"
    ).bind(body.status, resultPath, commitSha, body.update_id).run();
  } else if (path === "/internal/drafts/save") {
    if (!validDraftId(body.draft_id) || !draftKinds.has(body.kind)) {
      return response({ ok: false }, 400);
    }
    await ensureExtendedSchema(db);
    const taskUpdateId = Number.isSafeInteger(body.task_update_id) ? body.task_update_id : null;
    const caption = typeof body.caption === "string" ? body.caption.slice(0, 4096) : "";
    const artifactPath = typeof body.artifact_path === "string" ? body.artifact_path.slice(0, 240) : null;
    const adminMsgId = Number.isSafeInteger(body.admin_message_id) ? body.admin_message_id : null;
    const tgFileId = typeof body.telegram_file_id === "string" ? body.telegram_file_id.slice(0, 240) : null;
    const status = ["pending", "approved", "rejected", "published", "failed"].includes(body.status) ? body.status : "pending";
    await db.prepare(
      "INSERT INTO agent_drafts(draft_id, task_update_id, kind, caption, artifact_path, admin_message_id, telegram_file_id, status) " +
      "VALUES(?,?,?,?,?,?,?,?) " +
      "ON CONFLICT(draft_id) DO UPDATE SET " +
      "kind=excluded.kind, caption=excluded.caption, artifact_path=excluded.artifact_path, " +
      "admin_message_id=COALESCE(excluded.admin_message_id, agent_drafts.admin_message_id), " +
      "telegram_file_id=COALESCE(excluded.telegram_file_id, agent_drafts.telegram_file_id), " +
      "status=excluded.status, updated_at=datetime('now')"
    ).bind(body.draft_id, taskUpdateId, body.kind, caption, artifactPath, adminMsgId, tgFileId, status).run();
    if (validItem("draft", body.draft_id)) {
      await db.prepare("INSERT OR IGNORE INTO review_items(kind, item) VALUES('draft', ?)").bind(body.draft_id).run();
    }
  } else if (path === "/internal/drafts/mark-published") {
    if (!validDraftId(body.draft_id)) return response({ ok: false }, 400);
    await ensureExtendedSchema(db);
    const channelMsgId = Number.isSafeInteger(body.channel_message_id) ? body.channel_message_id : null;
    await db.prepare(
      "UPDATE agent_drafts SET status='published', published_message_id=?, updated_at=datetime('now') WHERE draft_id=?"
    ).bind(channelMsgId, body.draft_id).run();
    await db.prepare(
      "UPDATE agent_publications SET status='published', channel_message_id=?, updated_at=datetime('now') WHERE draft_id=?"
    ).bind(channelMsgId, body.draft_id).run();
  } else {
    return response({ ok: false }, 404);
  }
  return response({ ok: true });
}


// Dedicated independent media reviewer. Only this repository's authorized OIDC jobs
// may invoke it; no API key, public inference, external URLs, or paid provider fallback.
const visualModel = "@cf/google/gemma-4-26b-a4b-it";
async function visualReview(request, env) {
  if (!(await trustedRunner(request, ["instant-agent-run.yml", "agent-vision-check.yml"], () => {}, env))) {
    return response({ok:false},403);
  }
  if (!env.AI || typeof env.AI.run !== "function") return response({ok:false,reason:"vision_binding_missing"},503);
  const length = Number(request.headers.get("content-length") || 0);
  if (length > 2200000) return response({ok:false,reason:"payload_too_large"},413);
  const raw = await request.text();
  if (raw.length > 2200000) return response({ok:false,reason:"payload_too_large"},413);
  let input;
  try { input=JSON.parse(raw); } catch { return response({ok:false,reason:"invalid_json"},400); }
  if (typeof input?.prompt !== "string" || !input.prompt.trim() || input.prompt.length > 14000 ||
      !Array.isArray(input.images) || input.images.length < 1 || input.images.length > 5 ||
      !input.images.every(image => typeof image === "string" && image.length <= 850000 &&
        /^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(image))) {
    return response({ok:false,reason:"invalid_review_input"},400);
  }
  const control=await env.REVIEWS.prepare("SELECT paused FROM agent_control WHERE id=1").first();
  if (!control || control.paused!==0) return response({ok:false,reason:"paused_or_unknown"},409);
  try {
    const result = await env.AI.run(visualModel, {
      messages: [{role:"user",content:[{type:"text",text:input.prompt},
        ...input.images.map(url=>({type:"image_url",image_url:{url}}))]}],
      max_tokens: 1800, temperature:0.1, stream:false,
      chat_template_kwargs:{enable_thinking:false}, response_format:{type:"json_object"}
    });
    const choice=result?.choices?.[0];
    const content=choice?.message?.content;
    if (choice?.finish_reason!=="stop" || typeof content!=="string" || !content.trim())
      return response({ok:false,reason:"vision_incomplete"},502);
    let review;
    try{review=JSON.parse(content);}catch{return response({ok:false,reason:"vision_invalid_json"},502);}
    if (!review || typeof review!=="object" || Array.isArray(review))
      return response({ok:false,reason:"vision_invalid_json"},502);
    return response({ok:true,review,model:result.model||visualModel,request_id:result.id||null,
      usage:{prompt_tokens:result.usage?.prompt_tokens??null,completion_tokens:result.usage?.completion_tokens??null,
        total_tokens:result.usage?.total_tokens??null,neurons:result.usage?.neurons??null}});
  } catch(error) {
    // Do not expose provider secrets, error bodies, or original images.
    const message=String(error?.message||"");
    const reason=/3036|429|quota|limit|neurons/i.test(message)?"vision_quota_or_capacity":"vision_unavailable";
    return response({ok:false,reason},503);
  }
}

/* ------------------------------------------------------------------------- */
/* User moments: private S3 intake, Telegram moderation and public API.      */
/* ------------------------------------------------------------------------- */

const momentsAllowedOrigins = new Set([
  "https://yoursanctuary.ru",
  "https://www.yoursanctuary.ru",
  "https://digital-sanctuary.website.twcstorage.ru"
]);
const momentsMaxBytes = 20 * 1024 * 1024;
const momentsMaxCaption = 120;
const momentsDailyLimit = 3;
const momentsIdPattern = /^[A-Za-z0-9_-]{8,64}$/;
const momentsTokenPattern = /^[A-Za-z0-9_-]{32,128}$/;

function validMomentId(value) {
  return typeof value === "string" && momentsIdPattern.test(value);
}

function momentIso(value) {
  if (typeof value !== "string" || !value) return null;
  const normalized = value.includes("T") ? value : value.replace(" ", "T");
  return normalized.endsWith("Z") ? normalized : normalized + "Z";
}

function momentJson(value, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }
  });
}

function momentError(error, message, status = 400) {
  return momentJson({ ok: false, error, message }, status);
}

function momentCors(request, responseValue) {
  const origin = request.headers.get("Origin") || "";
  if (!momentsAllowedOrigins.has(origin)) return responseValue;
  responseValue.headers.set("Access-Control-Allow-Origin", origin);
  responseValue.headers.set("Access-Control-Allow-Methods", "GET,POST,DELETE,OPTIONS");
  responseValue.headers.set("Access-Control-Allow-Headers", "Content-Type, X-Moment-Token");
  responseValue.headers.set("Access-Control-Max-Age", "86400");
  responseValue.headers.set("Vary", "Origin");
  return responseValue;
}

function bytesToHex(value) {
  return Array.from(new Uint8Array(value), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function sha256Hex(value) {
  const bytes = typeof value === "string" ? encoder.encode(value) : value;
  return bytesToHex(await crypto.subtle.digest("SHA-256", bytes));
}

async function hmacSha256(key, value) {
  const keyBytes = typeof key === "string" ? encoder.encode(key) : key;
  const imported = await crypto.subtle.importKey(
    "raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]
  );
  const bytes = typeof value === "string" ? encoder.encode(value) : value;
  return new Uint8Array(await crypto.subtle.sign("HMAC", imported, bytes));
}

async function randomMomentToken() {
  const bytes = new Uint8Array(32);
  crypto.getRandomValues(bytes);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function momentEncryptionKey(env) {
  const secret = typeof env?.S3_SECRET_KEY === "string" ? env.S3_SECRET_KEY.trim() : "";
  if (!secret) return null;
  const digest = await crypto.subtle.digest(
    "SHA-256", encoder.encode(`yoursanctuary-moments-pending-v1:${secret}`)
  );
  return new Uint8Array(digest);
}

async function encryptMomentBytes(env, bytes) {
  const keyBytes = await momentEncryptionKey(env);
  if (!keyBytes) return null;
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "AES-GCM" }, false, ["encrypt"]);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, bytes));
  const output = new Uint8Array(16 + ciphertext.length);
  output.set([0x59, 0x53, 0x4d, 0x31], 0);
  output.set(iv, 4);
  output.set(ciphertext, 16);
  return output;
}

async function decryptMomentBytes(env, payload) {
  if (!(payload instanceof Uint8Array) || payload.length < 32) return null;
  if (payload[0] !== 0x59 || payload[1] !== 0x53 || payload[2] !== 0x4d || payload[3] !== 0x31) return null;
  const keyBytes = await momentEncryptionKey(env);
  if (!keyBytes) return null;
  try {
    const key = await crypto.subtle.importKey("raw", keyBytes, { name: "AES-GCM" }, false, ["decrypt"]);
    const iv = payload.slice(4, 16);
    const ciphertext = payload.slice(16);
    return new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, ciphertext));
  } catch {
    return null;
  }
}

async function ensureMomentsSchema(db) {
  await db.prepare(
    "CREATE TABLE IF NOT EXISTS moments (" +
    "id TEXT PRIMARY KEY, " +
    "manage_token TEXT NOT NULL UNIQUE, " +
    "object_key_pending TEXT, " +
    "object_key_public TEXT, " +
    "caption TEXT NOT NULL DEFAULT '', " +
    "status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','deleted')), " +
    "ip_hash TEXT NOT NULL, " +
    "device_hash TEXT, " +
    "created_at TEXT NOT NULL DEFAULT (datetime('now')), " +
    "updated_at TEXT NOT NULL DEFAULT (datetime('now')), " +
    "delete_after TEXT" +
    ")"
  ).run();
  await db.prepare("CREATE INDEX IF NOT EXISTS moments_status_created ON moments(status, created_at DESC)").run();
  await db.prepare("CREATE INDEX IF NOT EXISTS moments_created ON moments(created_at)").run();
  await db.prepare("CREATE INDEX IF NOT EXISTS moments_delete_after ON moments(status, delete_after)").run();
  await db.prepare("CREATE INDEX IF NOT EXISTS moments_ip_hash_created ON moments(ip_hash, created_at)").run();
  await db.prepare("CREATE INDEX IF NOT EXISTS moments_device_hash_created ON moments(device_hash, created_at)").run();
}

function s3PublicBase(env) {
  const rawEndpoint = typeof env?.S3_ENDPOINT === "string" && env.S3_ENDPOINT.trim()
    ? env.S3_ENDPOINT.trim() : "https://s3.twcstorage.ru";
  const bucket = typeof env?.S3_BUCKET === "string" && env.S3_BUCKET.trim()
    ? env.S3_BUCKET.trim() : "digital-sanctuary";
  try {
    return `${new URL(rawEndpoint).origin}/${encodeURIComponent(bucket)}`;
  } catch {
    return "https://s3.twcstorage.ru/digital-sanctuary";
  }
}

function encodeS3Key(key) {
  return String(key).split("/").map((part) => encodeURIComponent(part)).join("/");
}

function publicVideoUrl(env, key) {
  return `${s3PublicBase(env)}/${encodeS3Key(key)}`;
}

function momentsSiteOrigin(env) {
  const raw = typeof env?.SITE_ORIGIN === "string" && env.SITE_ORIGIN.trim()
    ? env.SITE_ORIGIN.trim() : "https://yoursanctuary.ru";
  try {
    return new URL(raw).origin;
  } catch {
    return "https://yoursanctuary.ru";
  }
}

function s3Settings(env) {
  const endpoint = typeof env?.S3_ENDPOINT === "string" && env.S3_ENDPOINT.trim()
    ? env.S3_ENDPOINT.trim().replace(/\/+$/, "") : "https://s3.twcstorage.ru";
  const bucket = typeof env?.S3_BUCKET === "string" && env.S3_BUCKET.trim()
    ? env.S3_BUCKET.trim() : "digital-sanctuary";
  const accessKey = typeof env?.S3_ACCESS_KEY === "string" ? env.S3_ACCESS_KEY.trim() : "";
  const secretKey = typeof env?.S3_SECRET_KEY === "string" ? env.S3_SECRET_KEY.trim() : "";
  const region = typeof env?.S3_REGION === "string" && env.S3_REGION.trim()
    ? env.S3_REGION.trim() : "ru-1";
  if (!accessKey || !secretKey) return null;
  try { new URL(endpoint); } catch { return null; }
  return { endpoint, bucket, accessKey, secretKey, region };
}

async function s3Fetch(config, method, options = {}) {
  const now = new Date();
  const amzDate = now.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  const dateStamp = amzDate.slice(0, 8);
  const body = options.body === undefined || options.body === null ? new Uint8Array(0) : options.body;
  const payloadHash = await sha256Hex(body);
  const host = new URL(config.endpoint).host;
  const canonicalUri = `/${encodeURIComponent(config.bucket)}/${encodeS3Key(options.key)}`;
  const headers = {
    host,
    "x-amz-content-sha256": payloadHash,
    "x-amz-date": amzDate
  };
  if (options.contentType) headers["content-type"] = options.contentType;
  if (options.cacheControl) headers["cache-control"] = options.cacheControl;
  if (options.acl) headers["x-amz-acl"] = options.acl;
  if (options.copySource) headers["x-amz-copy-source"] = options.copySource;
  if (options.metadataDirective) headers["x-amz-metadata-directive"] = options.metadataDirective;
  const names = Object.keys(headers).sort();
  const canonicalHeaders = names.map((name) => `${name}:${String(headers[name]).trim()}\n`).join("");
  const signedHeaders = names.join(";");
  const canonicalRequest = [method, canonicalUri, "", canonicalHeaders, signedHeaders, payloadHash].join("\n");
  const scope = `${dateStamp}/${config.region}/s3/aws4_request`;
  const stringToSign = ["AWS4-HMAC-SHA256", amzDate, scope, await sha256Hex(canonicalRequest)].join("\n");
  const kDate = await hmacSha256(`AWS4${config.secretKey}`, dateStamp);
  const kRegion = await hmacSha256(kDate, config.region);
  const kService = await hmacSha256(kRegion, "s3");
  const kSigning = await hmacSha256(kService, "aws4_request");
  const signature = bytesToHex(await hmacSha256(kSigning, stringToSign));
  const authorization = `AWS4-HMAC-SHA256 Credential=${config.accessKey}/${scope}, SignedHeaders=${signedHeaders}, Signature=${signature}`;
  delete headers.host;
  const requestHeaders = new Headers();
  for (const [name, value] of Object.entries(headers)) requestHeaders.set(name, value);
  requestHeaders.set("Authorization", authorization);
  const response = await fetch(`${new URL(config.endpoint).origin}${canonicalUri}`, {
    method,
    headers: requestHeaders,
    body: method === "PUT" ? body : undefined,
    redirect: "manual",
    signal: AbortSignal.timeout(60000)
  });
  if (!response.ok) {
    let detail = "";
    try { detail = (await response.text()).slice(0, 180); } catch { /* ignore */ }
    console.error("S3", method, response.status, detail);
  }
  return response;
}

async function s3PutObject(env, key, body, contentType, cacheControl, acl) {
  const config = s3Settings(env);
  if (!config) return false;
  try {
    const response = await s3Fetch(config, "PUT", { key, body, contentType, cacheControl, acl });
    return response.ok;
  } catch (error) {
    console.error("S3 put exception", error?.name || "Error", String(error?.message || "").slice(0, 200));
    return false;
  }
}

async function s3DeleteObject(env, key) {
  const config = s3Settings(env);
  if (!config) return false;
  try {
    const response = await s3Fetch(config, "DELETE", { key });
    return response.ok || response.status === 404;
  } catch { return false; }
}

async function s3GetObject(env, key) {
  const config = s3Settings(env);
  if (!config) return null;
  try {
    const response = await s3Fetch(config, "GET", { key });
    if (!response.ok) return null;
    return new Uint8Array(await response.arrayBuffer());
  } catch { return null; }
}

function clientIp(request) {
  const direct = request.headers.get("CF-Connecting-IP");
  if (direct && direct.trim()) return direct.trim();
  const forwarded = request.headers.get("X-Forwarded-For");
  if (forwarded) return forwarded.split(",")[0].trim();
  return "unknown";
}

async function countRecentMoments(db, ipHash, deviceHash) {
  const row = await db.prepare(
    "SELECT COUNT(*) AS n FROM moments WHERE created_at >= datetime('now','-1 day') " +
    "AND (ip_hash = ? OR (device_hash IS NOT NULL AND device_hash = ?))"
  ).bind(ipHash, deviceHash || "").first();
  return Number(row?.n || 0);
}

async function cleanupExpiredMoments(db, env) {
  if (!db) return 0;
  const due = await db.prepare(
    "SELECT id, object_key_pending, object_key_public FROM moments " +
    "WHERE status IN ('rejected','deleted') AND delete_after IS NOT NULL " +
    "AND delete_after <= datetime('now') ORDER BY delete_after LIMIT 50"
  ).all();
  let removed = 0;
  for (const item of due.results || []) {
    let ok = true;
    for (const key of [item.object_key_pending, item.object_key_public]) {
      if (!key) continue;
      if (!(await s3DeleteObject(env, key))) { ok = false; break; }
    }
    if (!ok) continue;
    await db.prepare(
      "UPDATE moments SET status='deleted', object_key_pending=NULL, object_key_public=NULL, " +
      "caption='', delete_after=NULL, updated_at=datetime('now') WHERE id=?"
    ).bind(item.id).run();
    removed += 1;
  }
  return removed;
}

function detectMomentVideo(bytes) {
  if (bytes.length >= 4 && bytes[0] === 0x1a && bytes[1] === 0x45 && bytes[2] === 0xdf && bytes[3] === 0xa3) {
    return { extension: "webm", mime: "video/webm" };
  }
  const limit = Math.min(bytes.length - 4, 64);
  for (let index = 0; index <= limit; index += 1) {
    if (bytes[index] === 0x66 && bytes[index + 1] === 0x74 &&
        bytes[index + 2] === 0x79 && bytes[index + 3] === 0x70) {
      return { extension: "mp4", mime: "video/mp4" };
    }
  }
  return null;
}

function optionalMomentNumber(value) {
  if (value === null || value === undefined) return null;
  const text = String(value).trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : NaN;
}

function validMomentDimensions(width, height) {
  if (!Number.isInteger(width) || !Number.isInteger(height)) return false;
  if (width <= 0 || height <= 0 || width > 720 || height > 1280 || height <= width) return false;
  return Math.abs(width / height - 9 / 16) <= 0.03;
}

function momentExtensionFromKey(key) {
  const match = /\.([A-Za-z0-9]+)$/.exec(String(key || ""));
  return match ? match[1].toLowerCase() : "";
}

function telegramSettings(env) {
  const token = typeof env?.TG_BOT_TOKEN === "string" ? env.TG_BOT_TOKEN.trim() : "";
  const base = typeof env?.TG_API_BASE_URL === "string" && env.TG_API_BASE_URL.trim()
    ? env.TG_API_BASE_URL.trim().replace(/\/+$/, "") : "https://api.telegram.org";
  return { token, base };
}

async function telegramCall(env, method, payload, timeoutMs = 30000) {
  const { token, base } = telegramSettings(env);
  if (!token) return { ok: false, reason: "missing_token" };
  try {
    const isForm = typeof FormData !== "undefined" && payload instanceof FormData;
    const response = await fetch(`${base}/bot${token}/${method}`, {
      method: "POST",
      headers: isForm ? undefined : { "Content-Type": "application/json" },
      body: isForm ? payload : JSON.stringify(payload),
      redirect: "manual",
      signal: AbortSignal.timeout(timeoutMs)
    });
    let data = null;
    try { data = await response.json(); } catch { /* keep null */ }
    if (!response.ok || !data?.ok) {
      return {
        ok: false,
        status: response.status,
        description: typeof data?.description === "string" ? data.description : null
      };
    }
    return { ok: true, result: data.result };
  } catch {
    return { ok: false, reason: "network" };
  }
}

async function momentsAdmin(db, env) {
  const config = await db.prepare("SELECT admin FROM webhook_config WHERE id=1").first();
  const configured = config && typeof config.admin === "string" ? config.admin.trim() : "";
  const fallback = typeof env?.TG_ADMIN_CHAT_ID === "string" ? env.TG_ADMIN_CHAT_ID.trim() : "";
  return configured || fallback;
}

async function sendMomentCard(env, admin, moment, bytes, mime, extension) {
  const caption = `Новый момент · ${moment.id}\n\n${moment.caption || "Без подписи"}\n\nПрава на видео и музыку подтверждены.`;
  const replyMarkup = JSON.stringify({
    inline_keyboard: [[
      { text: "✅ Опубликовать", callback_data: `moment:yes:${moment.id}` },
      { text: "❌ Отклонить", callback_data: `moment:no:${moment.id}` }
    ]]
  });
  const videoForm = new FormData();
  videoForm.append("chat_id", String(admin));
  videoForm.append("caption", caption);
  videoForm.append("supports_streaming", "true");
  videoForm.append("reply_markup", replyMarkup);
  videoForm.append("video", new Blob([bytes], { type: mime }), `${moment.id}.${extension}`);
  let sent = await telegramCall(env, "sendVideo", videoForm, 90000);
  if (sent.ok) return sent;
  const documentForm = new FormData();
  documentForm.append("chat_id", String(admin));
  documentForm.append("caption", caption);
  documentForm.append("reply_markup", replyMarkup);
  documentForm.append("document", new Blob([bytes], { type: mime }), `${moment.id}.${extension}`);
  sent = await telegramCall(env, "sendDocument", documentForm, 90000);
  return sent;
}

function publicMoment(row, env) {
  return {
    id: row.id,
    video_url: publicVideoUrl(env, row.object_key_public),
    caption: row.caption || "",
    created_at: momentIso(row.created_at),
    share_url: `${momentsSiteOrigin(env)}/#moment=${encodeURIComponent(row.id)}`
  };
}

function managedMoment(row, env) {
  const approved = row.status === "approved" && row.object_key_public;
  return {
    id: row.id,
    status: row.status,
    caption: row.caption || "",
    created_at: momentIso(row.created_at),
    updated_at: momentIso(row.updated_at),
    delete_after: row.delete_after ? momentIso(row.delete_after) : null,
    video_url: approved ? publicVideoUrl(env, row.object_key_public) : null,
    share_url: approved ? `${momentsSiteOrigin(env)}/#moment=${encodeURIComponent(row.id)}` : null
  };
}

async function uploadMoment(request, env, db) {
  const contentLength = Number(request.headers.get("content-length") || 0);
  if (contentLength > momentsMaxBytes + 1024 * 1024) {
    return momentError("file_too_large", "Видео больше 20 МБ. Выберите файл до 20 МБ.", 413);
  }
  let form;
  try { form = await request.formData(); } catch {
    return momentError("invalid_form", "Не удалось прочитать форму. Попробуйте ещё раз.", 400);
  }
  const file = form.get("file");
  if (!file || typeof file === "string" || typeof file.size !== "number") {
    return momentError("file_required", "Выберите видео.", 400);
  }
  if (file.size <= 0) return momentError("file_required", "Выберите видео.", 400);
  if (file.size > momentsMaxBytes) {
    return momentError("file_too_large", "Видео больше 20 МБ. Выберите файл до 20 МБ.", 413);
  }
  const rights = String(form.get("rights_confirmed") || "").trim().toLowerCase();
  if (!["true", "1", "on", "yes"].includes(rights)) {
    return momentError("rights_required", "Нужно подтвердить права на видео и музыку.", 400);
  }
  const rawCaption = form.get("caption");
  const caption = typeof rawCaption === "string" ? rawCaption.trim() : "";
  if (caption.length > momentsMaxCaption) {
    return momentError("caption_too_long", "Подпись не длиннее 120 символов.", 400);
  }
  const duration = optionalMomentNumber(form.get("duration"));
  if (duration !== null && (!Number.isFinite(duration) || duration < 4.9 || duration > 30.5)) {
    return momentError("invalid_duration", "Видео должно длиться от 5 до 30 секунд.", 400);
  }
  const width = optionalMomentNumber(form.get("width"));
  const height = optionalMomentNumber(form.get("height"));
  if (width !== null || height !== null) {
    if (!Number.isFinite(width) || !Number.isFinite(height) || !validMomentDimensions(width, height)) {
      return momentError("invalid_dimensions", "Видео должно быть вертикальным 9:16, не больше 720p.", 400);
    }
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  const detected = detectMomentVideo(bytes);
  if (!detected) {
    return momentError("unsupported_format", "Поддерживаются только MP4 и WebM.", 415);
  }
  const deviceId = String(form.get("device_id") || form.get("ip_hash") || "").trim().slice(0, 128);
  const ipHash = await sha256Hex(`ip:${clientIp(request)}`);
  const deviceHash = deviceId ? await sha256Hex(`device:${deviceId}`) : null;
  if (await countRecentMoments(db, ipHash, deviceHash) >= momentsDailyLimit) {
    return momentError("rate_limited", "Можно отправить не более 3 видео в сутки.", 429);
  }
  const admin = await momentsAdmin(db, env);
  if (!telegramSettings(env).token || !admin) {
    return momentError("moderation_not_configured", "Модерация временно недоступна. Попробуйте позже.", 503);
  }
  if (!s3Settings(env)) {
    return momentError("storage_not_configured", "Хранилище временно недоступно. Попробуйте позже.", 503);
  }
  const id = crypto.randomUUID();
  const manageToken = await randomMomentToken();
  const pendingKey = `moments/pending/${id}.${detected.extension}`;
  const encrypted = await encryptMomentBytes(env, bytes);
  if (!encrypted || !(await s3PutObject(env, pendingKey, encrypted, "application/octet-stream", "private, no-store", "private"))) {
    return momentError("storage_failed", "Не удалось сохранить видео. Попробуйте ещё раз.", 503);
  }
  let inserted;
  try {
    inserted = await db.prepare(
      "INSERT INTO moments(id, manage_token, object_key_pending, caption, status, ip_hash, device_hash) " +
      "SELECT ?, ?, ?, ?, 'pending', ?, ? " +
      "WHERE (SELECT COUNT(*) FROM moments WHERE created_at >= datetime('now','-1 day') " +
      "AND (ip_hash = ? OR (device_hash IS NOT NULL AND device_hash = ?))) < ? " +
      "RETURNING id, created_at"
    ).bind(id, manageToken, pendingKey, caption, ipHash, deviceHash, ipHash, deviceHash, momentsDailyLimit).first();
  } catch {
    await s3DeleteObject(env, pendingKey);
    return momentError("server_error", "Внутренняя ошибка. Попробуйте ещё раз.", 500);
  }
  if (!inserted) {
    await s3DeleteObject(env, pendingKey);
    return momentError("rate_limited", "Можно отправить не более 3 видео в сутки.", 429);
  }
  let sent;
  try {
    sent = await sendMomentCard(env, admin, { id, caption }, bytes, detected.mime, detected.extension);
  } catch {
    sent = { ok: false };
  }
  if (!sent.ok) {
    await s3DeleteObject(env, pendingKey);
    await db.prepare("DELETE FROM moments WHERE id=?").bind(id).run().catch(() => {});
    return momentError("moderation_unavailable", "Не удалось отправить видео на проверку. Попробуйте ещё раз.", 502);
  }
  return momentJson({
    ok: true,
    moment: {
      id,
      status: "pending",
      caption,
      created_at: momentIso(inserted.created_at) || new Date().toISOString()
    },
    manage_token: manageToken,
    manage_url: `${momentsSiteOrigin(env)}/#manage=${encodeURIComponent(manageToken)}`,
    message: "Видео отправлено на модерацию."
  }, 201);
}

async function approveMoment(db, env, id) {
  const row = await db.prepare("SELECT * FROM moments WHERE id=?").bind(id).first();
  if (!row) return { ok: false, reason: "not_found" };
  if (row.status !== "pending") return { ok: false, reason: "already", status: row.status };
  if (!row.object_key_pending) return { ok: false, reason: "storage_error" };
  const ciphertext = await s3GetObject(env, row.object_key_pending);
  if (!ciphertext) return { ok: false, reason: "storage_error" };
  const plaintext = await decryptMomentBytes(env, ciphertext);
  if (!plaintext) return { ok: false, reason: "storage_error" };
  const detected = detectMomentVideo(plaintext);
  if (!detected) return { ok: false, reason: "storage_error" };
  const publicKey = `moments/public/${id}.${detected.extension}`;
  if (!(await s3PutObject(env, publicKey, plaintext, detected.mime, "public, max-age=31536000, immutable", "public-read"))) {
    return { ok: false, reason: "storage_error" };
  }
  const updated = await db.prepare(
    "UPDATE moments SET status='approved', object_key_public=?, updated_at=datetime('now') " +
    "WHERE id=? AND status='pending' RETURNING id"
  ).bind(publicKey, id).first();
  if (!updated) {
    const current = await db.prepare("SELECT status FROM moments WHERE id=?").bind(id).first();
    if (!current || current.status !== "approved") await s3DeleteObject(env, publicKey);
    return { ok: false, reason: "already", status: current?.status || "deleted" };
  }
  await s3DeleteObject(env, row.object_key_pending);
  return { ok: true, public_key: publicKey };
}

async function rejectMoment(db, env, id) {
  const updated = await db.prepare(
    "UPDATE moments SET status='rejected', delete_after=datetime('now','+48 hours'), " +
    "updated_at=datetime('now') WHERE id=? AND status='pending' " +
    "RETURNING id, object_key_pending"
  ).bind(id).first();
  if (!updated) {
    const current = await db.prepare("SELECT status FROM moments WHERE id=?").bind(id).first();
    return { ok: false, reason: current ? "already" : "not_found", status: current?.status };
  }
  const extension = momentExtensionFromKey(updated.object_key_pending) || "mp4";
  await s3DeleteObject(env, `moments/public/${id}.${extension}`);
  return { ok: true };
}

async function handleMomentDecision(callback, choice, id, db, env, admin) {
  let result;
  try {
    await ensureMomentsSchema(db);
    result = choice === "yes" ? await approveMoment(db, env, id) : await rejectMoment(db, env, id);
  } catch {
    result = { ok: false, reason: "error" };
  }
  let answerText;
  if (result.ok) {
    answerText = choice === "yes"
      ? "Момент опубликован."
      : "Момент отклонён. Видео будет удалено через 48 часов.";
  } else if (result.reason === "already") {
    answerText = result.status === "approved" ? "Момент уже опубликован."
      : result.status === "rejected" ? "Момент уже отклонён."
        : result.status === "deleted" ? "Момент уже удалён."
          : "Решение уже принято.";
  } else if (result.reason === "not_found") {
    answerText = "Момент не найден.";
  } else {
    answerText = "Не удалось сохранить решение. Попробуйте ещё раз.";
  }
  await telegramCall(env, "answerCallbackQuery", {
    callback_query_id: callback.id,
    text: answerText,
    show_alert: true
  }, 15000);
  if (result.ok) {
    const notification = choice === "yes"
      ? `✅ Момент ${id} опубликован.`
      : `❌ Момент ${id} отклонён. Видео будет удалено через 48 часов.`;
    await telegramCall(env, "sendMessage", {
      chat_id: String(admin),
      text: notification,
      disable_web_page_preview: true
    }, 15000);
  }
  return response({ ok: true });
}

function decodeMomentPath(value) {
  try { return decodeURIComponent(value); } catch { return ""; }
}

async function momentsApi(request, env, ctx, pathname) {
  if (request.method === "OPTIONS") {
    return momentCors(request, new Response(null, { status: 204 }));
  }
  const send = (value) => momentCors(request, value);
  if (!env?.REVIEWS) {
    return send(momentError("service_unavailable", "Сервис временно недоступен.", 503));
  }
  const db = env.REVIEWS;
  try {
    await ensureMomentsSchema(db);
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(cleanupExpiredMoments(db, env).catch(() => {}));
    }
    if (pathname === "/api/moments/upload") {
      if (request.method !== "POST") return send(momentError("method_not_allowed", "Метод не поддерживается.", 405));
      return send(await uploadMoment(request, env, db));
    }
    if (pathname === "/api/moments") {
      if (request.method !== "GET") return send(momentError("method_not_allowed", "Метод не поддерживается.", 405));
      const rows = await db.prepare(
        "SELECT id, object_key_public, caption, created_at FROM moments " +
        "WHERE status='approved' AND object_key_public IS NOT NULL " +
        "ORDER BY created_at DESC LIMIT 100"
      ).all();
      return send(momentJson({ ok: true, moments: (rows.results || []).map((row) => publicMoment(row, env)) }));
    }
    const manageMatch = pathname.match(/^\/api\/moments\/manage\/([^/]+)$/);
    if (manageMatch) {
      if (request.method !== "GET") return send(momentError("method_not_allowed", "Метод не поддерживается.", 405));
      const token = decodeMomentPath(manageMatch[1]);
      if (!momentsTokenPattern.test(token)) return send(momentError("not_found", "Ссылка не найдена.", 404));
      const row = await db.prepare("SELECT * FROM moments WHERE manage_token=?").bind(token).first();
      if (!row) return send(momentError("not_found", "Ссылка не найдена.", 404));
      return send(momentJson({ ok: true, moment: managedMoment(row, env) }));
    }
    const idMatch = pathname.match(/^\/api\/moments\/([^/]+)$/);
    if (idMatch) {
      const id = decodeMomentPath(idMatch[1]);
      if (!validMomentId(id)) return send(momentError("not_found", "Момент не найден.", 404));
      if (request.method === "GET") {
        const row = await db.prepare(
          "SELECT id, object_key_public, caption, created_at FROM moments " +
          "WHERE id=? AND status='approved' AND object_key_public IS NOT NULL"
        ).bind(id).first();
        if (!row) return send(momentError("not_found", "Момент не найден.", 404));
        return send(momentJson({ ok: true, moment: publicMoment(row, env) }));
      }
      if (request.method === "DELETE") {
        const url = new URL(request.url);
        let token = request.headers.get("X-Moment-Token") || url.searchParams.get("manage_token") ||
          url.searchParams.get("token") || "";
        if (!token && (request.headers.get("content-type") || "").includes("application/json")) {
          try {
            const body = await request.json();
            if (body && typeof body.manage_token === "string") token = body.manage_token;
          } catch { /* empty or invalid body */ }
        }
        if (!momentsTokenPattern.test(token)) {
          return send(momentError("manage_token_required", "Нужен код управления.", 403));
        }
        const row = await db.prepare("SELECT * FROM moments WHERE id=? AND manage_token=?").bind(id, token).first();
        if (!row) return send(momentError("not_found", "Момент не найден.", 404));
        if (row.status === "deleted") return send(momentJson({ ok: true, id, status: "deleted" }));
        for (const key of [row.object_key_pending, row.object_key_public]) {
          if (!key) continue;
          if (!(await s3DeleteObject(env, key))) {
            return send(momentError("storage_failed", "Не удалось удалить видео. Попробуйте ещё раз.", 503));
          }
        }
        await db.prepare(
          "UPDATE moments SET status='deleted', object_key_pending=NULL, object_key_public=NULL, " +
          "caption='', delete_after=NULL, updated_at=datetime('now') WHERE id=?"
        ).bind(id).run();
        return send(momentJson({ ok: true, id, status: "deleted" }));
      }
      return send(momentError("method_not_allowed", "Метод не поддерживается.", 405));
    }
    return send(momentError("not_found", "Не найдено.", 404));
  } catch {
    return send(momentError("server_error", "Внутренняя ошибка. Попробуйте ещё раз.", 500));
  }
}

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    try {
      if (pathname.startsWith("/api/moments")) return await momentsApi(request, env, ctx, pathname);
      if (pathname === "/health" && request.method === "GET") {
        await env.REVIEWS.prepare("SELECT 1 FROM review_items LIMIT 1").first();
        await env.REVIEWS.prepare("SELECT 1 FROM agent_tasks LIMIT 1").first();
        return response({ ok: true, agent_queue: true });
      }
      if (pathname === "/internal/vision/review" && request.method === "POST") return await visualReview(request, env);
      if (pathname === "/telegram" && request.method === "POST") return await telegram(request, env.REVIEWS, env);
      if (pathname === "/internal/agent-pause" && request.method === "GET") {
        let stage = "denied";
        if (!(await trustedRunner(request, instantWorkflows, reason => { stage = reason; }, env))) {
          // Fixed diagnostic categories only, never claim values, tokens, or secrets.
          const denied = response({ ok: false }, 403);
          denied.headers.set("X-YS-Auth-Stage", stage);
          return denied;
        }
        const control = await env.REVIEWS.prepare("SELECT paused FROM agent_control WHERE id=1").first();
        if (!control || ![0, 1].includes(control.paused)) return response({ ok: false }, 503);
        return response({ ok: true, paused: control.paused });
      }
      if (pathname.startsWith("/internal/")) return await runner(request, env.REVIEWS, pathname, env);
      return response({ ok: false }, 404);
    } catch {
      return response({ ok: false }, 503);
    }
  },
  async scheduled(event, env) {
    if (!env?.REVIEWS) return;
    await cleanupExpiredMoments(env.REVIEWS, env).catch(() => {});
  },
  __test: {
    s3PutObject,
    s3GetObject,
    s3DeleteObject,
    cleanupExpiredMoments,
    ensureMomentsSchema
  }
};
