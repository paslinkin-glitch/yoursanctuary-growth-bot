import test from 'node:test';
import assert from 'node:assert/strict';
import {decisionText,renderDecision,validateDecision,resolveDecision,bodyHash,canStartNext,claimDisposition} from './decision-gate.mjs';
import {validateDelivery} from './delivery-gate.mjs';
const concept={kind:'concept',task_ref:'123',concept:'Город уступает место утреннему лесу.',reference_url:'https://example.org/photo/123',reference_inspected:true,reference_observation:'Открытая композиция и спокойный свет.'};
const blocker={kind:'blocker',task_ref:'123',reason:'Не найден лицензированный клип',options:['Подготовить фото-коллаж','Отклонить задачу']};
const evidence={task_ref:'123',status:'blocked',commit_sha:'a'.repeat(40),message_id:12};
const receipt=d=>({decision:d,body_sha256:bodyHash(decisionText(d))});
const reply=prompt=>({update_id:'124',status:'queued',prompt});
test('historical concept receipt is verifiable but new concept render and delivery are forbidden',()=>{
 const body=decisionText(concept),r=receipt(concept);
 assert.match(body,/✅ Утвердить 123/);
 assert.match(body,/❌ Другая 123/);
 assert.equal(validateDecision(body,r,'123').kind,'concept');
 assert.throws(()=>renderDecision(concept),/Concept approval is disabled/);
 assert.throws(()=>validateDelivery(body,r,null,'123'),/Concept approval is disabled/);
 assert.throws(()=>validateDelivery(body,null,null,undefined),/Concept approval is disabled/);
 assert.throws(()=>validateDelivery(body,null,null,'123'));
 assert.throws(()=>validateDelivery(body+'!',r,null,'123'));
 assert.throws(()=>validateDelivery(body,r,null,'999'));
 assert.throws(()=>decisionText({...concept,reference_inspected:false}));
 assert.throws(()=>decisionText({...concept,reference_url:'https://chatgpt.com/library?file_id=private'}));
});
test('blocker offers explicit alternatives and never bypasses exact receipt',()=>{
 const body=decisionText(blocker),r=receipt(blocker);
 assert.equal(renderDecision(blocker),body);
 assert.match(body,/Предложения: 1\)/);
 assert.equal(validateDelivery(body,r,null,'123'),true);
 assert.throws(()=>validateDelivery('Блокер: просто причина',null,null,'123'));
 assert.throws(()=>decisionText({...blocker,options:[]}));
 assert.throws(()=>decisionText({...blocker,options:['https://chatgpt.com/library?file_id=private']}));
});
test('approved, revised and blocked decisions are bound to exact queued owner reply and proven sent request',()=>{
 const body=decisionText(concept),r=receipt(concept);
 assert.equal(resolveDecision(body,r,evidence,reply('✅ Утвердить 123')).choice,'approve');
 assert.equal(resolveDecision(body,r,evidence,reply('❌ Другая 123')).choice,'revise');
 assert.throws(()=>resolveDecision(body,r,evidence,reply('✅ Утвердить 999')));
 assert.throws(()=>resolveDecision(body,r,evidence,reply('✅')));
 assert.throws(()=>resolveDecision(body,r,{...evidence,status:'drafted'},reply('✅ Утвердить 123')));
 assert.throws(()=>resolveDecision(body,r,{...evidence,message_id:0},reply('✅ Утвердить 123')));
 assert.throws(()=>resolveDecision(body,r,evidence,{...reply('✅ Утвердить 123'),update_id:'123'}));
 const b=decisionText(blocker),br=receipt(blocker);
 assert.equal(resolveDecision(b,br,evidence,reply('1 123')).choice,'1');
 assert.throws(()=>resolveDecision(b,br,evidence,reply('3 123')));
});
test('run budget stops at the third task, 40 minutes or 30000 measured tokens',()=>{
 const base={started_at_ms:100,now_ms:200,tasks_started:2,tokens_used:29999};
 assert.equal(canStartNext(base),true);
 assert.equal(canStartNext({...base,tasks_started:3}),false);
 assert.equal(canStartNext({...base,now_ms:100+40*60*1000}),false);
 assert.equal(canStartNext({...base,tokens_used:30000}),false);
 assert.equal(canStartNext({...base,tokens_used:null}),true);
 assert.throws(()=>canStartNext({...base,tokens_used:-1}));
});

test('immutable decision claim rejects a second reply and allows only same-update recovery',()=>{
 const b=decisionText(concept),r=receipt(concept),c=resolveDecision(b,r,evidence,reply('✅ Утвердить 123'));
 assert.equal(claimDisposition(c), 'new');
 assert.equal(claimDisposition(c,{...c}), 'resume');
 assert.equal(claimDisposition({...c,reply_update_id:'125'},c), 'duplicate');
 assert.equal(claimDisposition({...c,choice:'revise'},c), 'duplicate');
});
test('mixed blocker permits only exact single blocker line and proven status',()=>{
 const body='MEDIA_IMAGE: https://chatgpt.com/library?file_id=libfile_fixture&account_id=personal\n'+decisionText(blocker);
 const r={decision:blocker,body_sha256:bodyHash(body)};
 assert.equal(resolveDecision(body,r,evidence,reply('2 123')).choice,'2');
 assert.throws(()=>resolveDecision(body+'\nБлокер: extra',{...r,body_sha256:bodyHash(body+'\nБлокер: extra')},evidence,reply('2 123')));
});

test('temporary owner budget is automatically reverted at UTC reset',()=>{
 const start=Date.parse("2026-12-17T12:00:00Z");
 const expiry=Date.parse("2026-12-18T00:00:00Z");
 const base={started_at_ms:start,now_ms:start,tasks_started:0,tokens_used:30000};
 assert.equal(canStartNext(base),true);
 assert.equal(canStartNext({...base,tokens_used:59999}),true);
 assert.equal(canStartNext({...base,tokens_used:60000}),false);
 assert.equal(canStartNext({...base,started_at_ms:expiry,now_ms:expiry}),false);
});
