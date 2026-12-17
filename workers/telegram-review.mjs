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
        ", требуют внимания " + (n.blocked || 0) + "."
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

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    try {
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
  }
};
