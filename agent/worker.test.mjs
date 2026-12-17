import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import worker from '../workers/telegram-review.mjs';
function setup() {
  const db=new DatabaseSync(':memory:');
  db.exec(readFileSync(new URL('../workers/telegram-review.sql',import.meta.url),'utf8'));
  // The deployed queue already has agent_control; provision only the in-memory test fixture.
  db.exec('CREATE TABLE IF NOT EXISTS agent_control (id INTEGER PRIMARY KEY, paused INTEGER NOT NULL, last_event_at INTEGER NOT NULL, last_update_id INTEGER NOT NULL); INSERT INTO agent_control VALUES (1,0,0,0);');
  db.prepare('INSERT INTO webhook_config(id,admin,secret,bridge_key) VALUES(1,?,?,?)').run('42','test-secret','test-bridge');
  const REVIEWS={prepare(sql){return make(sql,[]);}};
  function make(sql,args){return {bind(...a){return make(sql,a)},async first(){return db.prepare(sql).get(...args)||null},async all(){return {results:db.prepare(sql).all(...args)}},async run(){return db.prepare(sql).run(...args)}}}
  const message=(id,text,who=42,chat=42,type='private')=>({update_id:id,message:{from:{id:who},chat:{id:chat,type},text}});
  const req=async(update,secret='test-secret')=>await worker.fetch(new Request('https://test.local/telegram',{method:'POST',headers:{'X-Telegram-Bot-Api-Secret-Token':secret,'Content-Type':'application/json'},body:JSON.stringify(update)}),{REVIEWS});
  return {db,req,message,REVIEWS};
}
test('only private authenticated owner can queue; dedup same update; /status no task',async()=>{
  let {db,req,message}=setup();
  assert.equal((await req(message(1,'тест'),'bad')).status,403);
  await req(message(2,'чужой',99,99)); await req(message(3,'группа',42,42,'group'));
  const good=await (await req(message(4,'Напиши пост'))).json();
  assert.equal(good.method,'sendMessage');assert.match(good.text,/№4/);
  const dup=await (await req(message(4,'Напиши пост'))).json();assert.equal(dup.ok,true);
  const status=await (await req(message(5,'/status'))).json();assert.match(status.text,/ожидают 1/);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM agent_tasks').get().n,1);
  db.prepare("UPDATE agent_tasks SET status='blocked' WHERE update_id=4").run();
  const blocked=await (await req(message(6,'/status'))).json();
  assert.match(blocked.text,/не выполнены 1/);
  assert.doesNotMatch(blocked.text,/требуют внимания/);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM agent_tasks').get().n,1);
});
test('old callbacks still recorded and acknowledged',async()=>{
  let {db,req}=setup();
  db.prepare("INSERT INTO review_items(kind,item) VALUES('test','legacy')").run();
  const res=await (await req({update_id:9,callback_query:{id:'id',from:{id:42},message:{chat:{id:42,type:'private'}},data:'test:yes:legacy'}})).json();
  assert.equal(res.method,'answerCallbackQuery');assert.equal(db.prepare("SELECT choice FROM review_items WHERE item='legacy'").get().choice,'yes');
});
test('health includes agent queue and does not expose data',async()=>{
  let {REVIEWS}=setup();
  const r=await worker.fetch(new Request('https://test.local/health'),{REVIEWS});
  assert.deepEqual(await r.json(),{ok:true,agent_queue:true});
});
test('reject long, slash and nontext requests',async()=>{
  let {db,req,message}=setup();
  for(const m of [message(10,'x'.repeat(1501)),message(11,'/publish'),message(12,undefined)]) assert.equal((await req(m)).status,200);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM agent_tasks').get().n,0);
});

test('Telegram decision keyboard replies are authenticated queued text and deduplicated',async()=>{
  let {db,req,message}=setup();
  await req(message(20,'✅ Утвердить 123'));
  await req(message(20,'✅ Утвердить 123'));
  await req(message(21,'❌ Другая 123'));
  await req(message(22,'1 123'));
  await req(message(23,'✅ Утвердить 123',99,99));
  assert.deepEqual(db.prepare('SELECT update_id,prompt,status FROM agent_tasks ORDER BY update_id').all().map(x=>({...x})),[
   {update_id:20,prompt:'✅ Утвердить 123',status:'queued'},
   {update_id:21,prompt:'❌ Другая 123',status:'queued'},
   {update_id:22,prompt:'1 123',status:'queued'}]);
});

test('queued task triggers GitHub repository_dispatch when GITHUB_DISPATCH_TOKEN is present',async(t)=>{
  let {db,REVIEWS,message}=setup();
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls.push({url,method:init.method,headers:init.headers,body:JSON.parse(init.body)});
    return new Response(null,{status:204});
  });
  const res=await worker.fetch(new Request('https://test.local/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify(message(30,'Сделай фото и текст про вечернюю тишину'))
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token',GITHUB_REPO:'owner/repo'});
  const json=await res.json();
  assert.equal(json.method,'sendMessage');
  assert.match(json.text,/№30/);
  assert.match(json.text,/сразу запущено/);
  assert.equal(calls.length,1);
  assert.equal(calls[0].url,'https://api.github.com/repos/owner/repo/dispatches');
  assert.equal(calls[0].body.event_type,'telegram_command');
  assert.equal(calls[0].body.client_payload.action,'telegram_task');
  assert.equal(calls[0].body.client_payload.update_id,30);
  assert.equal(calls[0].body.client_payload.worker_url,'https://test.local');
  assert.equal(db.prepare('SELECT status FROM agent_tasks WHERE update_id=30').get().status,'queued');
});

test('paused agent does not trigger repository_dispatch',async(t)=>{
  let {db,REVIEWS,message}=setup();
  db.prepare('UPDATE agent_control SET paused=1 WHERE id=1').run();
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url)=>{calls.push(url);return new Response(null,{status:204});});
  const res=await worker.fetch(new Request('https://test.local/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify(message(31,'Новый пост'))
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token'});
  const json=await res.json();
  assert.match(json.text,/на паузе/);
  assert.equal(calls.length,0);
});

test('/publish and publish:go button trigger publish dispatch without queuing agent_tasks and deduplicate',async(t)=>{
  let {db,REVIEWS,message}=setup();
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls.push({url,body:JSON.parse(init.body)});
    return new Response(null,{status:204});
  });
  const cmdRes=await worker.fetch(new Request('https://test.local/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify(message(40,'/publish draft_abc'))
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token',GITHUB_REPO:'owner/repo'});
  const cmdJson=await cmdRes.json();
  assert.match(cmdJson.text,/публикации запущена/);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM agent_tasks').get().n,0);
  assert.equal(calls.length,1);
  assert.equal(calls[0].body.client_payload.action,'publish');
  assert.equal(calls[0].body.client_payload.draft_id,'draft_abc');
  assert.equal(calls[0].body.client_payload.worker_url,'https://test.local');

  const btn1=await (await worker.fetch(new Request('https://test.local/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify({update_id:41,callback_query:{id:'cb1',from:{id:42},message:{chat:{id:42,type:'private'},message_id:77},data:'publish:go:draft_xyz'}})
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token',GITHUB_REPO:'owner/repo'})).json();
  assert.equal(btn1.method,'answerCallbackQuery');
  assert.match(btn1.text,/запущена/);
  assert.equal(calls.length,2);
  assert.equal(calls[1].body.client_payload.worker_url,'https://test.local');

  const btnDup=await (await worker.fetch(new Request('https://test.local/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify({update_id:42,callback_query:{id:'cb2',from:{id:42},message:{chat:{id:42,type:'private'},message_id:77},data:'publish:go:draft_xyz'}})
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token',GITHUB_REPO:'owner/repo'})).json();
  assert.match(btnDup.text,/уже запущена/);
  assert.equal(calls.length,2);
});

test('internal task and draft routes reject anonymous requests and work with X-Review-Key',async()=>{
  let {REVIEWS,req,message}=setup();
  await req(message(50,'Задача 50'));
  const anon=await worker.fetch(new Request('https://test.local/internal/tasks/pending'),{REVIEWS});
  assert.equal(anon.status,403);
  const authHeaders={'X-Review-Key':'test-bridge','Content-Type':'application/json'};
  const pending=await (await worker.fetch(new Request('https://test.local/internal/tasks/pending',{headers:authHeaders}),{REVIEWS})).json();
  assert.equal(pending.ok,true);
  assert.equal(pending.tasks.length,1);
  assert.equal(pending.tasks[0].update_id,50);

  const claimed=await (await worker.fetch(new Request('https://test.local/internal/tasks/claim',{method:'POST',headers:authHeaders,body:JSON.stringify({update_id:50})}),{REVIEWS})).json();
  assert.equal(claimed.claimed,true);
  assert.equal(claimed.task.status,'drafted');

  const saved=await (await worker.fetch(new Request('https://test.local/internal/drafts/save',{method:'POST',headers:authHeaders,body:JSON.stringify({draft_id:'d50',task_update_id:50,kind:'photo',caption:'Кадр тишины',admin_message_id:101,telegram_file_id:'AgAC_test'})}),{REVIEWS})).json();
  assert.equal(saved.ok,true);

  const fetched=await (await worker.fetch(new Request('https://test.local/internal/drafts/get?draft_id=latest',{headers:authHeaders}),{REVIEWS})).json();
  assert.equal(fetched.draft.draft_id,'d50');
  assert.equal(fetched.draft.telegram_file_id,'AgAC_test');
});

test('draft:no revise callback dispatches worker_url in client_payload',async(t)=>{
  let {REVIEWS}=setup();
  const authHeaders={'X-Review-Key':'test-bridge','Content-Type':'application/json'};
  await worker.fetch(new Request('https://custom-sub.workers.dev/internal/drafts/save',{
    method:'POST',
    headers:authHeaders,
    body:JSON.stringify({draft_id:'d60',task_update_id:60,kind:'photo',caption:'Черновик 60'})
  }),{REVIEWS});
  const calls=[];
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls.push({url,body:JSON.parse(init.body)});
    return new Response(null,{status:204});
  });
  const rev=await (await worker.fetch(new Request('https://custom-sub.workers.dev/telegram',{
    method:'POST',
    headers:{'X-Telegram-Bot-Api-Secret-Token':'test-secret','Content-Type':'application/json'},
    body:JSON.stringify({update_id:61,callback_query:{id:'cb60',from:{id:42},message:{chat:{id:42,type:'private'},message_id:88},data:'draft:no:d60'}})
  }),{REVIEWS,GITHUB_DISPATCH_TOKEN:'ghp_test_token',GITHUB_REPO:'owner/repo'})).json();
  assert.equal(rev.method,'answerCallbackQuery');
  assert.match(rev.text,/Переделка запущена/);
  assert.equal(calls.length,1);
  assert.equal(calls[0].body.client_payload.action,'revise');
  assert.equal(calls[0].body.client_payload.draft_id,'d60');
  assert.equal(calls[0].body.client_payload.worker_url,'https://custom-sub.workers.dev');
});
test('vision rejects unsigned callers without using AI',async()=>{
  let {REVIEWS}=setup();
  let calls=0;
  const r=await worker.fetch(new Request('https://test.local/internal/vision/review',{
    method:'POST',headers:{'Content-Type':'application/json','X-Review-Key':'test-bridge'},
    body:JSON.stringify({prompt:'test',images:['data:image/jpeg;base64,aA==']})
  }),{REVIEWS,AI:{run:async()=>{calls++;return {};}}});
  assert.equal(r.status,403);assert.equal(calls,0);
});
