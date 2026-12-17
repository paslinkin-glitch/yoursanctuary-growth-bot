import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
export const bodyHash = s => createHash("sha256").update(s.trim(),"utf8").digest("hex");
const id = s => typeof s==="string" && /^[1-9]\d{0,15}$/.test(s);
const commitSha = s => typeof s==="string" && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(s);
const line = (s,n) => typeof s==="string" && s===s.trim() && s.length>0 && s.length<=n && !/[\r\n\x00-\x1f]/u.test(s);
const publicRef = s => {try{const u=new URL(s);return u.protocol==="https:"&&!u.username&&!u.password&&!u.hash&&u.hostname!=="chatgpt.com"&&!/token|secret|key|signature|auth/i.test(u.search)&&line(s,500)}catch{return false}};
function check(x,msg){if(!x)throw new Error(msg)}
export function decisionText(d){
 check(d && id(d.task_ref),"Decision requires the exact Telegram task ID");
 if(d.kind==="concept"){
  check(line(d.concept,400)&&publicRef(d.reference_url)&&d.reference_inspected===true&&line(d.reference_observation,300),"Concept requires concise idea and inspected public reference");
  check(!/https?:\/\//iu.test(d.concept),"Put the public reference on its dedicated line");
  return `Концепция №${d.task_ref}\n${d.concept}\nРеференс: ${d.reference_url}\n\n✅ Утвердить ${d.task_ref}\n❌ Другая ${d.task_ref}`;
 }
 check(d.kind==="blocker"&&line(d.reason,350)&&! /https?:\/\//iu.test(d.reason),"Blocker requires a specific safe reason");
 check(Array.isArray(d.options)&&d.options.length>=1&&d.options.length<=2&&d.options.every(s=>line(s,130)&&!/https?:\/\//iu.test(s))&&new Set(d.options).size===d.options.length,"Blocker requires one or two distinct feasible alternatives");
 return `Блокер: ${d.reason}. Поручение №${d.task_ref}. Предложения: ${d.options.map((s,i)=>`${i+1}) ${s}`).join("; ")}. Напишите цифру варианта и номер поручения: ${d.options.map((_,i)=>`${i+1} ${d.task_ref}`).join(" или ")}.`;
}
// Historical concept receipts remain verifiable, but only blockers may be newly rendered.
export function renderDecision(d){
 check(d?.kind==="blocker","Concept approval is disabled");
 return decisionText(d);
}
export function validateDecision(body,report,taskRef,{mixed=false}={}){
 check(report&&report.body_sha256===bodyHash(body),"Decision requires receipt bound to exact body");
 const d=report.decision;
 check(d?.task_ref===taskRef,"Decision must match this Telegram order");
 const expected=decisionText(d);
 if(mixed && d.kind==="blocker" && /^\s*MEDIA_(?:IMAGE|VIDEO):/m.test(body)){
  const blockers=body.split(/\r?\n/).map(s=>s.trim()).filter(s=>s.startsWith("Блокер:"));
  check(blockers.length===1&&blockers[0]===expected,"Mixed blocker must exactly match its receipt");
 }else{
  check(body.trim()===expected,"Decision body must exactly match its receipt");
  check(!/MEDIA_(?:IMAGE|VIDEO):|CAPTION_BEGIN|CAPTION_END|chatgpt\.com\/library/i.test(body),"Decision cannot contain media or caption protocol");
 }
 return d;
}
// A reply is a new authenticated Telegram update. Request task ID acts as the unique concept version.
// Delivery/status and the actual prompt must be fetched independently from existing queue/workflow evidence.
export function resolveDecision(body,report,evidence,reply){
 const d=validateDecision(body,report,evidence?.task_ref,{mixed:true});
 check(evidence.status==="blocked"&&commitSha(evidence.commit_sha)&&Number.isSafeInteger(evidence.message_id)&&evidence.message_id>0,"Decision request lacks proven delivery and final blocked status");
 check(reply&&id(reply.update_id)&&reply.update_id!==d.task_ref&&reply.status==="queued"&&typeof reply.prompt==="string","Decision must be a new queued owner reply");
 const a=reply.prompt.trim().replace(/\s+/gu," ");
 let choice;
 if(d.kind==="concept"){
  if(a===`✅ Утвердить ${d.task_ref}`)choice="approve";
  if(a===`❌ Другая ${d.task_ref}`)choice="revise";
 }else{
  for(let i=0;i<d.options.length;i++)if(a===`${i+1} ${d.task_ref}`)choice=String(i+1);
 }
 check(choice,"Reply does not match this decision/version or offered choice");
 return {task_ref:d.task_ref,reply_update_id:reply.update_id,choice,request_body_sha256:report.body_sha256,request_commit_sha:evidence.commit_sha,request_message_id:evidence.message_id};
}
// The caller creates a new immutable GitHub file atomically only on "new".
// Existing claims are never overwritten, including different Telegram update IDs.
export function claimDisposition(candidate,existing=null){
 check(candidate&&id(candidate.task_ref)&&id(candidate.reply_update_id),"Invalid candidate decision claim");
 if(existing===null)return "new";
 const keys=["task_ref","reply_update_id","choice","request_body_sha256","request_commit_sha","request_message_id"];
 return keys.every(k=>Object.hasOwn(existing,k)&&existing[k]===candidate[k])?"resume":"duplicate";
}
export const RUN_LIMITS=Object.freeze({max_tasks:3,max_ms:40*60*1000,token_budget:80000});
export function runLimitsAt(started_at_ms){
 try{
  const p=JSON.parse(readFileSync(new URL("./temporary-token-budget.json",import.meta.url),"utf8"));
  const start=Date.parse(p.starts_at),end=Date.parse(p.expires_at);
  const ownerTestWindow=p.starts_at==="2026-12-17T22:00:00Z"&&p.expires_at==="2026-12-18T00:00:00Z";
  const dailyCeiling=ownerTestWindow?700000:300000;
  if(start<=started_at_ms&&started_at_ms<end&&end-start<=86400000&&
     Number.isSafeInteger(p.token_budget)&&p.token_budget>=RUN_LIMITS.token_budget&&p.token_budget<=2*RUN_LIMITS.token_budget&&
     Number.isSafeInteger(p.max_daily_tokens)&&p.max_daily_tokens>=150000&&p.max_daily_tokens<=dailyCeiling)
   return {...RUN_LIMITS,token_budget:p.token_budget};
 }catch{}
 return RUN_LIMITS;
}
export function canStartNext({started_at_ms,now_ms,tasks_started,tokens_used=null}){
 check(Number.isSafeInteger(started_at_ms)&&Number.isSafeInteger(now_ms)&&now_ms>=started_at_ms&&Number.isInteger(tasks_started)&&tasks_started>=0,"Invalid run accounting");
 check(tokens_used===null||(Number.isSafeInteger(tokens_used)&&tokens_used>=0),"Invalid token accounting");
 return tasks_started<RUN_LIMITS.max_tasks&&now_ms-started_at_ms<RUN_LIMITS.max_ms&&(tokens_used===null||tokens_used<runLimitsAt(started_at_ms).token_budget);
}
export function canStartNextStrict({started_at_ms,now_ms,tasks_started,tokens_used}){
 check(Number.isSafeInteger(tokens_used)&&tokens_used>=0,"Strict run accounting requires measured non-null tokens_used");
 return canStartNext({started_at_ms,now_ms,tasks_started,tokens_used});
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 try{
  const [mode,...args]=process.argv.slice(2);
  const json=p=>JSON.parse(readFileSync(p,"utf8"));
  if(mode==="--render"&&args.length===1)console.log(renderDecision(json(args[0])));
  else if(mode==="--resolve"&&args.length===4)console.log(JSON.stringify(resolveDecision(readFileSync(args[0],"utf8"),json(args[1]),json(args[2]),json(args[3]))));
  else if(mode==="--claim-check"&&(args.length===1||args.length===2)){const result=claimDisposition(json(args[0]),args.length===2?json(args[1]):null);console.log(result);if(result==="duplicate")process.exitCode=1}
  else if(mode==="--can-start"&&args.length===1){const ok=canStartNext(json(args[0]));console.log(ok?"RUN_BUDGET_PASS":"RUN_BUDGET_STOP");if(!ok)process.exitCode=1}
  else if(mode==="--can-start-strict"&&args.length===1){const ok=canStartNextStrict(json(args[0]));console.log(ok?"RUN_BUDGET_PASS":"RUN_BUDGET_STOP");if(!ok)process.exitCode=1}
  else throw new Error("Usage: --render decision.json | --resolve request.txt receipt.json delivery.json reply.json | --claim-check candidate.json [existing.json] | --can-start budget.json | --can-start-strict budget.json");
 }catch(e){console.error("DECISION_GATE_REJECTED:",e.message);process.exitCode=1}
}
