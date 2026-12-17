import { readFileSync } from "node:fs";
import { bodyHash, validateDecision, decisionText } from "./decision-gate.mjs";
export { bodyHash };
import { pathToFileURL } from "node:url";
import { assess } from "./quality-gate.mjs";
import { validateCatalog } from "./material-catalog.mjs";
const linePattern=/^MEDIA_(IMAGE|VIDEO): (https:\/\/chatgpt\.com\/library\?file_id=libfile_[a-zA-Z0-9]+&account_id=personal)$/;

// The exact approved site is not the obsolete Latin public brand.
export function obsoletePublicBrand(text){
 const cleaned=String(text||"").replace(/(?<![\w./@=\-])(?:https?:\/\/)?(?:www\.)?yoursanctuary\.ru(?=$|[/?#\s,!?;:)\]»"']|\.(?:$|\s))/giu,"");
 return /смени\s+мир\s+свайпом|\bYOURSANCTUARY\b/iu.test(cleaned);
}

export function validateDelivery(body,report,catalog,taskRef){
 if(report?.decision?.kind==="concept"||/^\s*Концепция №/u.test(body))throw new Error("Concept approval is disabled; deliver finished materials or an unavoidable blocker");
 const lines=body.split(/\r?\n/).map(l=>l.trim());
 const media=lines.filter(l=>l.startsWith("MEDIA_IMAGE:")||l.startsWith("MEDIA_VIDEO:")).map(l=>{
   const m=l.match(linePattern);if(!m)throw new Error("Invalid final media reference");return {kind:m[1]==="IMAGE"?"image":"video_review",url:m[2]};
 });
 if(!media.length){
   // Reject using an ordinary text body to bypass the media gate.
   if(lines.some(l=>/https:\/\/chatgpt\.com\/library\?file_id=libfile_[a-zA-Z0-9]+/i.test(l)))throw new Error("Private media link requires explicit MEDIA protocol");
   if(taskRef&&(/^Блокер:/u.test(body.trim())||report?.decision)){
     validateDecision(body,report,taskRef);
     if(obsoletePublicBrand(body))throw new Error("Obsolete public brand in decision");
     return true;
   }
   if(taskRef) {
     if(!report||report.body_sha256!==bodyHash(body)||assess(report).status!=="ready")throw new Error("Ready text requires exact accepted Quality Gate receipt");
     if(report.requested.some(s=>s.kind==="text")&&obsoletePublicBrand(body))throw new Error("Obsolete slogan or public name in creative text");
   }
   return true;
 }
 if(!report||!Array.isArray(report.requested)||!Array.isArray(report.results))throw new Error("Media requires private Quality Gate receipt");
 if(taskRef&&report.body_sha256!==bodyHash(body))throw new Error("Receipt not bound to exact final message");
 const blockers=lines.filter(l=>l.startsWith("Блокер:"));
 if(blockers.length||report.decision){
   if(blockers.length!==1||report.decision?.kind!=="blocker"||report.decision.task_ref!==taskRef||blockers[0]!==decisionText(report.decision))throw new Error("Mixed media blocker must match an exact constructive decision receipt");
 }
 validateCatalog(catalog);
 const q=assess(report);
 if(lines.includes("CAPTION_BEGIN")&&(!q.stages.some(s=>s.kind==="text"&&s.state==="accepted")||obsoletePublicBrand(lines.slice(lines.indexOf("CAPTION_BEGIN")+1,lines.indexOf("CAPTION_END")).join(" "))))throw new Error("Caption must pass text gate without obsolete brand or slogan");
 for(const m of media){
   const matching=report.results.filter(r=>r.delivery_url===m.url&&q.stages.some(s=>s.id===r.id&&s.kind===m.kind&&s.state==="accepted"));
   if(matching.length!==1)throw new Error("Missing accepted Quality Gate status for exact final media URL");
   const r=matching[0];
   const entry=catalog.entries.find(e=>e.id===r.catalog_id&&e.kind===m.kind&&e.artifact_sha256===r.artifact_sha256&&e.delivery_url===m.url);
   if(!entry||entry.task_ref!==taskRef)throw new Error("Exact final media missing from catalog for this Telegram order");
   if(m.kind==="image"){
     let s=r.checks.image_source_search;if(s.route==="licensed_photo"&&!entry.source_sha256s.includes(s.source_sha256))throw new Error("Catalog must include selected photograph hash");
   }else{
     if(!r.checks.video_source_policy.source_clips.every(s=>entry.source_sha256s.includes(s.sha256)))throw new Error("Catalog must include all licensed video sources");
     if(!report.results.some(h=>h.delivery_url===m.url&&h.artifact_sha256===r.artifact_sha256&&q.stages.some(s=>s.id===h.id&&s.kind==="video_handoff"&&s.state==="accepted")))throw new Error("Missing verified video handoff");
   }
 }
 if(lines.some(l=>!l.startsWith("MEDIA_")&&/https:\/\/chatgpt\.com\/library\?file_id=libfile_[a-zA-Z0-9]+/i.test(l)))throw new Error("Additional unverified media link");
 return true;
}

// Direct private Telegram documents use an explicit two-phase receipt.
// Never treat the preparation as proof of delivery; existing Library protocol is unchanged.
export function validateTelegramAttachment(body,report,catalog,taskRef,confirm=false){
 if(!/^\d+$/.test(taskRef)||report?.task_ref!==taskRef||report.body_sha256!==bodyHash(body)||
    report.delivery_transport!=="telegram_private_document"||report.decision)
   throw new Error("Direct document receipt not bound to exact owner task/description");
 if(body.trim().length===0||body.trim().length>600||obsoletePublicBrand(body))
   throw new Error("Invalid direct document caption");
 const probe=report.technical_delivery_probe;
 if(!probe||probe.run_id!==50015449367||probe.job_id!==154175326292||probe.message_id!==240||probe.verified_bytes!==380)
   throw new Error("Verified original-document transport required");
 validateCatalog(catalog);
 const assessed=assess(report,{requirePhotoTypography:!confirm||report.photo_typography_policy_version===1});
 if(assessed.status!=="ready"||!assessed.stages.some(s=>s.kind==="text"&&s.state==="accepted"))
   throw new Error("Direct delivery requires every stage accepted");
 const stages=assessed.stages.filter(s=>["image","video_review"].includes(s.kind));
 if(stages.length!==1)throw new Error("Exactly one selected final artifact is required");
 const s=stages[0],r=report.results.find(x=>x.id===s.id),hash=r.artifact_sha256,url="telegram-private-document:sha256:"+hash;
 if(!/^[a-f0-9]{64}$/.test(hash)||r.delivery_url!==url)throw new Error("Exact attachment hash missing");
 const entry=catalog.entries.find(e=>e.id===r.catalog_id&&e.task_ref===taskRef&&e.kind===s.kind&&e.artifact_sha256===hash&&e.delivery_url===url);
 if(!entry)throw new Error("Exact accepted catalog entry missing");
 if(s.kind==="image"&&!entry.source_sha256s.includes(r.checks.image_source_search.source_sha256))throw new Error("Selected photograph hash missing");
 if(s.kind==="video_review"){
    if(!r.checks.video_source_policy.source_clips.every(c=>entry.source_sha256s.includes(c.sha256)))throw new Error("Missing exact original clip");
    if(!report.results.some(h=>h.delivery_url===url&&h.artifact_sha256===hash&&assessed.stages.some(x=>x.id===h.id&&x.kind==="video_handoff"&&x.state==="accepted")))throw new Error("Missing accepted video handoff");
 }
 if(confirm){
    const p=report.delivery_proof;
    if(report.delivery_status!=="verified"||p?.private_chat_verified!==true||p.sha256!==hash||!Number.isInteger(p.message_id)||p.message_id<=0||
       !Number.isInteger(p.verified_bytes)||p.verified_bytes<=0||p.verified_bytes>19000000)
       throw new Error("No verified original bytes in private Telegram");
 }else if(report.delivery_status!=="prepared"||report.delivery_proof)throw new Error("Preparation cannot claim delivery");
 return true;
}

if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 try{
  if(["--prepare-telegram","--confirm-telegram"].includes(process.argv[2])){
    const [mode,body,receipt,catalog,task]=process.argv.slice(2);
    validateTelegramAttachment(readFileSync(body,"utf8"),JSON.parse(readFileSync(receipt,"utf8")),JSON.parse(readFileSync(catalog,"utf8")),task,mode==="--confirm-telegram");
    console.log(mode==="--confirm-telegram"?"PRIVATE_DOCUMENT_DELIVERY_PASS":"PRIVATE_DOCUMENT_PREPARATION_PASS");
  }else{
  const path=process.argv[2];if(!path||!path.endsWith(".txt"))throw new Error("Expected inbox TXT path");
  const body=readFileSync(path,"utf8"),hasMedia=/^\s*MEDIA_(IMAGE|VIDEO):/m.test(body);
  const task=path.match(/(?:^|\/)agent-task-(\d+)(?:-retry1)?\.txt$/);
  if(hasMedia&&!task)throw new Error("Media delivery requires a Telegram order id");
  const requireReceipt=hasMedia||!!task;
  validateDelivery(body,requireReceipt?JSON.parse(readFileSync(path.replace(/\.txt$/,".quality.json"),"utf8")):null,hasMedia?JSON.parse(readFileSync(new URL("./material-catalog.json",import.meta.url),"utf8")):null,task?.[1]);
  console.log("PRIVATE_DELIVERY_GATE_PASS");
  }
 }catch(e){console.error("Delivery gate rejected:",e.message);process.exitCode=1}
}