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