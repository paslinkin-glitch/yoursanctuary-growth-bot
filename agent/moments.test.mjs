import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import worker from '../workers/telegram-review.mjs';

const SQL = readFileSync(new URL('../workers/telegram-review.sql', import.meta.url), 'utf8');
const MP4 = Uint8Array.from([0, 0, 0, 0x18, 0x66, 0x74, 0x79, 0x70, 0x6d, 0x70, 0x34, 0x32, 0, 0, 0, 0]);
let updateId = 900000;

function setup() {
  const db = new DatabaseSync(':memory:');
  db.exec(SQL);
  db.exec('CREATE TABLE IF NOT EXISTS agent_control (id INTEGER PRIMARY KEY, paused INTEGER NOT NULL, last_event_at INTEGER NOT NULL, last_update_id INTEGER NOT NULL); INSERT INTO agent_control VALUES (1,0,0,0);');
  db.prepare('INSERT INTO webhook_config(id,admin,secret,bridge_key) VALUES(1,?,?,?)').run('42', 'test-secret', 'test-bridge');
  const REVIEWS = { prepare(sql) { return make(sql, []); } };
  function make(sql, args) {
    return {
      bind(...next) { return make(sql, next); },
      async first() { return db.prepare(sql).get(...args) || null; },
      async all() { return { results: db.prepare(sql).all(...args) }; },
      async run() { return db.prepare(sql).run(...args); }
    };
  }
  const env = {
    REVIEWS,
    TG_BOT_TOKEN: '123456:TEST_TOKEN',
    S3_ACCESS_KEY: 'test-access',
    S3_SECRET_KEY: 'test-secret-key',
    S3_BUCKET: 'digital-sanctuary',
    S3_ENDPOINT: 'https://s3.twcstorage.ru'
  };
  return { db, env, REVIEWS };
}

function installFetchMock(t, calls, options = {}) {
  const objects = new Map();
  t.mock.method(globalThis, 'fetch', async (input, init = {}) => {
    const url = typeof input === 'string' ? input : input.url;
    const method = String(init.method || 'GET').toUpperCase();
    const headers = new Headers(init.headers || {});
    calls.push({ url, method, headers, body: init.body || null });
    if (url.startsWith('https://s3.twcstorage.ru/')) {
      const key = decodeURIComponent(new URL(url).pathname.replace(/^\/digital-sanctuary\//, ''));
      if (method === 'PUT') {
        objects.set(key, init.body || new Uint8Array(0));
        return new Response('', { status: 200 });
      }
      if (method === 'GET') {
        if (!objects.has(key)) return new Response('', { status: 404 });
        return new Response(objects.get(key), { status: 200 });
      }
      if (method === 'DELETE') {
        objects.delete(key);
        return new Response(null, { status: 204 });
      }
      return new Response('', { status: 200 });
    }
    if (url.startsWith('https://api.telegram.org/')) {
      if (options.failTelegram) {
        return Response.json({ ok: false, description: 'forced failure' }, { status: 500 });
      }
      return Response.json({ ok: true, result: { message_id: calls.length } });
    }
    return new Response('unexpected', { status: 500 });
  });
  return objects;
}

function uploadRequest({
  bytes = MP4,
  filename = 'moment.mp4',
  type = 'video/mp4',
  caption = 'Тихий момент',
  rights = 'true',
  device = 'device-1',
  ip = '203.0.113.5',
  duration = '12',
  width = '720',
  height = '1280'
} = {}) {
  const form = new FormData();
  form.append('file', new Blob([bytes], { type }), filename);
  form.append('caption', caption);
  if (rights !== null) form.append('rights_confirmed', rights);
  form.append('device_id', device);
  if (duration !== null) form.append('duration', duration);
  if (width !== null) form.append('width', width);
  if (height !== null) form.append('height', height);
  return new Request('https://test.local/api/moments/upload', {
    method: 'POST',
    headers: { 'CF-Connecting-IP': ip },
    body: form
  });
}

function callbackRequest(id, choice) {
  updateId += 1;
  return new Request('https://test.local/telegram', {
    method: 'POST',
    headers: {
      'X-Telegram-Bot-Api-Secret-Token': 'test-secret',
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      update_id: updateId,
      callback_query: {
        id: `callback-${updateId}`,
        from: { id: 42 },
        message: { chat: { id: 42, type: 'private' }, message_id: 77 },
        data: `moment:${choice}:${id}`
      }
    })
  });
}

test('upload stores a private pending object; approving publishes it and returns it publicly', async (t) => {
  const { db, env } = setup();
  const calls = [];
  const objects = installFetchMock(t, calls);

  const upload = await worker.fetch(uploadRequest({ ip: '203.0.113.5', device: 'device-a' }), env);
  assert.equal(upload.status, 201);
  const uploaded = await upload.json();
  assert.equal(uploaded.ok, true);
  assert.match(uploaded.manage_token, /^[A-Za-z0-9_-]{32,}$/);
  assert.equal(uploaded.manage_url, `https://yoursanctuary.ru/#manage=${uploaded.manage_token}`);
  const id = uploaded.moment.id;

  const row = db.prepare('SELECT * FROM moments WHERE id=?').get(id);
  assert.equal(row.status, 'pending');
  assert.equal(row.object_key_pending, `moments/pending/${id}.mp4`);
  assert.equal(row.object_key_public, null);
  assert.ok(row.ip_hash);
  assert.ok(row.device_hash);
  assert.notEqual(row.ip_hash, 'device-a');

  const s3Put = calls.find((call) => call.method === 'PUT' && call.url.includes(`/moments/pending/${id}.mp4`));
  assert.ok(s3Put);
  assert.equal(s3Put.headers.get('x-amz-acl'), 'private');
  assert.equal(s3Put.headers.get('content-type'), 'application/octet-stream');
  assert.match(s3Put.headers.get('authorization'), /^AWS4-HMAC-SHA256 Credential=test-access\//);
  assert.match(s3Put.headers.get('x-amz-content-sha256'), /^[0-9a-f]{64}$/);
  const pendingBytes = objects.get(`moments/pending/${id}.mp4`);
  assert.ok(pendingBytes);
  assert.notDeepEqual(Array.from(pendingBytes), Array.from(MP4));
  assert.equal(Array.from(pendingBytes.slice(0, 4)).map((byte) => String.fromCharCode(byte)).join(''), 'YSM1');

  const card = calls.find((call) => call.url.endsWith('/sendVideo'));
  assert.ok(card);
  assert.equal(card.body.get('chat_id'), '42');
  assert.match(card.body.get('caption'), /Тихий момент/);
  const keyboard = JSON.parse(card.body.get('reply_markup'));
  assert.equal(keyboard.inline_keyboard[0][0].callback_data, `moment:yes:${id}`);
  assert.equal(keyboard.inline_keyboard[0][1].callback_data, `moment:no:${id}`);
  assert.equal(keyboard.inline_keyboard[0][0].text, '✅ Опубликовать');

  let publicList = await (await worker.fetch(new Request('https://test.local/api/moments'), env)).json();
  assert.deepEqual(publicList, { ok: true, moments: [] });

  const beforeApproval = calls.length;
  const decision = await worker.fetch(callbackRequest(id, 'yes'), env);
  assert.equal(decision.status, 200);
  const approved = db.prepare('SELECT * FROM moments WHERE id=?').get(id);
  assert.equal(approved.status, 'approved');
  assert.equal(approved.object_key_public, `moments/public/${id}.mp4`);

  const approvalCalls = calls.slice(beforeApproval);
  assert.ok(approvalCalls.some((call) => call.method === 'GET' && call.url.includes(`/moments/pending/${id}.mp4`)));
  const publicPut = approvalCalls.find((call) => call.method === 'PUT' && call.url.includes(`/moments/public/${id}.mp4`));
  assert.ok(publicPut);
  assert.equal(publicPut.headers.get('x-amz-acl'), 'public-read');
  assert.equal(publicPut.headers.get('content-type'), 'video/mp4');
  assert.equal(publicPut.headers.get('cache-control'), 'public, max-age=31536000, immutable');
  assert.deepEqual(Array.from(publicPut.body), Array.from(MP4));
  assert.ok(approvalCalls.some((call) => call.method === 'DELETE' && call.url.includes(`/moments/pending/${id}.mp4`)));
  assert.ok(approvalCalls.some((call) => call.url.endsWith('/answerCallbackQuery')));
  assert.ok(approvalCalls.some((call) => call.url.endsWith('/sendMessage')));

  publicList = await (await worker.fetch(new Request('https://test.local/api/moments'), env)).json();
  assert.equal(publicList.moments.length, 1);
  assert.deepEqual(publicList.moments[0], {
    id,
    video_url: `https://s3.twcstorage.ru/digital-sanctuary/moments/public/${id}.mp4`,
    caption: 'Тихий момент',
    created_at: publicList.moments[0].created_at,
    share_url: `https://yoursanctuary.ru/#moment=${id}`
  });
  assert.match(publicList.moments[0].created_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);

  const single = await (await worker.fetch(new Request(`https://test.local/api/moments/${id}`), env)).json();
  assert.equal(single.moment.id, id);
  const manage = await (await worker.fetch(new Request(`https://test.local/api/moments/manage/${uploaded.manage_token}`), env)).json();
  assert.equal(manage.moment.status, 'approved');
  assert.equal(manage.moment.video_url, publicList.moments[0].video_url);
  assert.equal(manage.moment.share_url, publicList.moments[0].share_url);

  const wrongToken = await worker.fetch(new Request(`https://test.local/api/moments/${id}?manage_token=${'x'.repeat(43)}`, { method: 'DELETE' }), env);
  assert.equal(wrongToken.status, 404);
  assert.equal(db.prepare('SELECT status FROM moments WHERE id=?').get(id).status, 'approved');

  const deleted = await worker.fetch(new Request(`https://test.local/api/moments/${id}?manage_token=${uploaded.manage_token}`, { method: 'DELETE' }), env);
  assert.equal(deleted.status, 200);
  assert.equal((await deleted.json()).status, 'deleted');
  const deletedRow = db.prepare('SELECT * FROM moments WHERE id=?').get(id);
  assert.equal(deletedRow.status, 'deleted');
  assert.equal(deletedRow.object_key_pending, null);
  assert.equal(deletedRow.object_key_public, null);
  assert.equal(deletedRow.caption, '');
  assert.ok(calls.some((call) => call.method === 'DELETE' && call.url.includes(`/moments/public/${id}.mp4`)));

  publicList = await (await worker.fetch(new Request('https://test.local/api/moments'), env)).json();
  assert.deepEqual(publicList.moments, []);
  const afterDelete = await (await worker.fetch(new Request(`https://test.local/api/moments/manage/${uploaded.manage_token}`), env)).json();
  assert.equal(afterDelete.moment.status, 'deleted');
});

test('rejecting keeps the private object with a 48-hour deadline and cleanup deletes it', async (t) => {
  const { db, env } = setup();
  const calls = [];
  installFetchMock(t, calls);
  const upload = await (await worker.fetch(uploadRequest({ ip: '203.0.113.6', device: 'device-b' }), env)).json();
  const id = upload.moment.id;

  await worker.fetch(callbackRequest(id, 'no'), env);
  const rejected = db.prepare('SELECT * FROM moments WHERE id=?').get(id);
  assert.equal(rejected.status, 'rejected');
  assert.match(rejected.delete_after, /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/);
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM moments WHERE id=?').get(id).n, 1);

  const list = await (await worker.fetch(new Request('https://test.local/api/moments'), env)).json();
  assert.deepEqual(list.moments, []);

  db.prepare("UPDATE moments SET delete_after=datetime('now','-1 hour') WHERE id=?").run(id);
  calls.length = 0;
  await worker.scheduled({}, env, { waitUntil() {} });
  const cleaned = db.prepare('SELECT * FROM moments WHERE id=?').get(id);
  assert.equal(cleaned.status, 'deleted');
  assert.equal(cleaned.object_key_pending, null);
  assert.equal(cleaned.caption, '');
  assert.ok(calls.some((call) => call.method === 'DELETE' && call.url.includes(`/moments/pending/${id}.mp4`)));
});

test('the upload limit is three per device/IP per day', async (t) => {
  const { env } = setup();
  const calls = [];
  installFetchMock(t, calls);
  for (let index = 0; index < 3; index += 1) {
    const response = await worker.fetch(uploadRequest({
      ip: '203.0.113.7',
      device: 'device-c',
      caption: `Момент ${index}`
    }), env);
    assert.equal(response.status, 201);
  }
  const sameIpSameDevice = await worker.fetch(uploadRequest({ ip: '203.0.113.7', device: 'device-c' }), env);
  assert.equal(sameIpSameDevice.status, 429);
  assert.equal((await sameIpSameDevice.json()).error, 'rate_limited');
  const otherIpSameDevice = await worker.fetch(uploadRequest({ ip: '203.0.113.8', device: 'device-c' }), env);
  assert.equal(otherIpSameDevice.status, 429);
  const sameIpOtherDevice = await worker.fetch(uploadRequest({ ip: '203.0.113.7', device: 'device-other' }), env);
  assert.equal(sameIpOtherDevice.status, 429);
});

test('upload rejects missing rights, oversized files, bad caption, format, duration and geometry', async (t) => {
  const { db, env } = setup();
  const calls = [];
  installFetchMock(t, calls);

  const noRights = await worker.fetch(uploadRequest({ rights: '', ip: '203.0.113.9' }), env);
  assert.equal(noRights.status, 400);
  assert.equal((await noRights.json()).error, 'rights_required');

  const noRightsField = await worker.fetch(uploadRequest({ rights: null, ip: '203.0.113.9' }), env);
  assert.equal(noRightsField.status, 400);
  assert.equal((await noRightsField.json()).error, 'rights_required');

  const tooBig = await worker.fetch(uploadRequest({
    bytes: new Uint8Array(20 * 1024 * 1024 + 1),
    ip: '203.0.113.9'
  }), env);
  assert.equal(tooBig.status, 413);
  assert.equal((await tooBig.json()).error, 'file_too_large');

  const caption = await worker.fetch(uploadRequest({ caption: 'x'.repeat(121), ip: '203.0.113.9' }), env);
  assert.equal(caption.status, 400);
  assert.equal((await caption.json()).error, 'caption_too_long');

  const duration = await worker.fetch(uploadRequest({ duration: '31', ip: '203.0.113.9' }), env);
  assert.equal(duration.status, 400);
  assert.equal((await duration.json()).error, 'invalid_duration');

  const landscape = await worker.fetch(uploadRequest({ width: '1280', height: '720', ip: '203.0.113.9' }), env);
  assert.equal(landscape.status, 400);
  assert.equal((await landscape.json()).error, 'invalid_dimensions');

  const wrongFormat = await worker.fetch(uploadRequest({
    bytes: new TextEncoder().encode('not a video'),
    filename: 'bad.mp4',
    ip: '203.0.113.9'
  }), env);
  assert.equal(wrongFormat.status, 415);
  assert.equal((await wrongFormat.json()).error, 'unsupported_format');

  assert.equal(calls.length, 0);
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM moments').get().n, 0);
});

test('CORS allows the landing and app origins and preflight is public', async () => {
  const { env } = setup();
  for (const origin of ['https://yoursanctuary.ru', 'https://digital-sanctuary.website.twcstorage.ru']) {
    const response = await worker.fetch(new Request('https://test.local/api/moments', {
      method: 'OPTIONS',
      headers: { Origin: origin }
    }), env);
    assert.equal(response.status, 204);
    assert.equal(response.headers.get('Access-Control-Allow-Origin'), origin);
    assert.match(response.headers.get('Access-Control-Allow-Methods'), /DELETE/);
  }
  const denied = await worker.fetch(new Request('https://test.local/api/moments', {
    method: 'OPTIONS',
    headers: { Origin: 'https://evil.example' }
  }), env);
  assert.equal(denied.headers.get('Access-Control-Allow-Origin'), null);
});

test('public API requests schedule expired moderation cleanup', async (t) => {
  const { db, env } = setup();
  const calls = [];
  installFetchMock(t, calls);
  const upload = await (await worker.fetch(uploadRequest({ ip: '203.0.113.11', device: 'device-e' }), env)).json();
  const id = upload.moment.id;
  await worker.fetch(callbackRequest(id, 'no'), env);
  db.prepare("UPDATE moments SET delete_after=datetime('now','-1 hour') WHERE id=?").run(id);
  const waits = [];
  const response = await worker.fetch(new Request('https://test.local/api/moments'), env, {
    waitUntil(promise) { waits.push(promise); }
  });
  assert.equal(response.status, 200);
  assert.equal(waits.length, 1);
  await Promise.all(waits);
  assert.equal(db.prepare('SELECT status FROM moments WHERE id=?').get(id).status, 'deleted');
  assert.ok(calls.some((call) => call.method === 'DELETE' && call.url.includes(`/moments/pending/${id}.mp4`)));
});

test('Telegram failure removes the pending object and row', async (t) => {
  const { db, env } = setup();
  const calls = [];
  installFetchMock(t, calls, { failTelegram: true });
  const response = await worker.fetch(uploadRequest({ ip: '203.0.113.10', device: 'device-d' }), env);
  assert.equal(response.status, 502);
  assert.equal((await response.json()).error, 'moderation_unavailable');
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM moments').get().n, 0);
  assert.ok(calls.some((call) => call.method === 'DELETE' && call.url.includes('/moments/pending/')));
});
