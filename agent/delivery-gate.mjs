import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { assess } from "./quality-gate.mjs";
const linePattern = /^MEDIA_(IMAGE|VIDEO): (https:\/\/chatgpt\.com\/library\?file_id=libfile_[a-zA-Z0-9]+&account_id=personal)$/;
export function validateDelivery(body, report) {
  const media = body.split(/\r?\n/).map(l=>l.trim()).filter(l=>l.startsWith("MEDIA_IMAGE:")||l.startsWith("MEDIA_VIDEO:")).map(l=>{
    const m=l.match(linePattern);if(!m)throw new Error("Invalid final media reference");return {kind:m[1]==="IMAGE"?"image":"video_review",url:m[2]};
  });
  if (!media.length) return true;
  if (!report || !Array.isArray(report.requested) || !Array.isArray(report.results)) throw new Error("Media requires private Quality Gate receipt");
  const q=assess(report);
  for (const m of media) {
    const matching=report.results.filter(r=>r.delivery_url===m.url && q.stages.some(s=>s.id===r.id&&s.kind===m.kind&&s.state==="accepted"));
    if (matching.length!==1) throw new Error("Missing accepted Quality Gate status for exact final media URL");
    if (m.kind==="video_review" && !report.results.some(r=>r.delivery_url===m.url && r.artifact_sha256===matching[0].artifact_sha256 && q.stages.some(s=>s.id===r.id&&s.kind==="video_handoff"&&s.state==="accepted"))) throw new Error("Missing verified video handoff");
  }
  return true;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 try{
  const path=process.argv[2];
  if(!path||!path.endsWith(".txt"))throw new Error("Expected inbox TXT path");
  const body=readFileSync(path,"utf8");
  if(/^\s*MEDIA_(IMAGE|VIDEO):/m.test(body)) {
    validateDelivery(body,JSON.parse(readFileSync(path.replace(/\.txt$/,".quality.json"),"utf8")));
  }
  console.log("PRIVATE_DELIVERY_GATE_PASS");
 }catch(e){console.error("Delivery gate rejected:",e.message);process.exitCode=1}
}
