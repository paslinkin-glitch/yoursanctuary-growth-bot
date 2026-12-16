import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const ok=(x,m)=>{if(!x)throw new Error(m)};
const sha=s=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
const str=s=>typeof s==="string"&&s.trim().length>0;
const norm=s=>String(s||"").normalize("NFKC").toLowerCase().replace(/[\s\p{P}\p{S}]+/gu," ").trim();
const source=s=>{try{let u=new URL(s);return u.origin+u.pathname.replace(/\/$/,"")}catch{return s}};
const intersect=(a,b)=>a.some(x=>b.includes(x));
export function validateEntry(e) {
 ok(e&&str(e.id)&&typeof e.task_ref==="string"&&/^\d+$/.test(e.task_ref)&&["image","video_review"].includes(e.kind)&&["ad","organic"].includes(e.purpose),"Invalid catalog entry");
 ok(e.status==="accepted"&&sha(e.artifact_sha256)&&str(e.delivery_url)&&str(e.title)&&str(e.story_key)&&str(e.scene_key)&&str(e.description),"Catalog requires exact accepted sample and original concept");
 ok(Array.isArray(e.source_sha256s)&&e.source_sha256s.length>0&&e.source_sha256s.every(sha)&&new Set(e.source_sha256s).size===e.source_sha256s.length,"Catalog requires actual inspected source hashes");
 ok(Array.isArray(e.source_refs)&&e.source_refs.length>0&&e.source_refs.every(str),"Catalog requires actual source refs");
 ok(e.revision_of===undefined||str(e.revision_of)&&e.owner_requested_revision===true,"Revision requires explicit owner instruction");
 return true;
}
export function validateCatalog(c) {
 ok(c?.version===1&&Array.isArray(c.entries)&&Array.isArray(c.legacy_uninspected),"Invalid catalog");
 const ids=new Set(),hashes=new Set(c.legacy_uninspected.map(e=>e.artifact_sha256).filter(sha));
 for(const e of c.entries) {
   validateEntry(e);
   ok(!ids.has(e.id)&&!hashes.has(e.artifact_sha256),"Duplicate exact catalog hash or id");
   const parent=e.revision_of&&c.entries.find(x=>x.id===e.revision_of);
   if(e.revision_of)ok(ids.has(e.revision_of)&&parent.kind===e.kind,"Revision must be of an earlier same-kind record");
   for(const p of c.entries.slice(0,c.entries.indexOf(e))){
     if(parent&&(p.id===parent.id||p.id===parent.revision_of||parent.revision_of&&p.revision_of===parent.revision_of))continue;
     ok(!intersect(e.source_sha256s,p.source_sha256s)&&!intersect(e.source_refs.map(source),p.source_refs.map(source)),"Repeated source across distinct artworks");
     ok(norm(e.story_key)!==norm(p.story_key)&&norm(e.scene_key)!==norm(p.scene_key),"Repeated storyboard or composition across formats");
   }
   ids.add(e.id);hashes.add(e.artifact_sha256);
 }
 return true;
}
export function validateAppend(previous,current){
 validateCatalog(previous);validateCatalog(current);
 ok(JSON.stringify(previous.legacy_uninspected)===JSON.stringify(current.legacy_uninspected),"Legacy evidence is immutable");
 ok(current.entries.length>=previous.entries.length&&previous.entries.every((e,i)=>JSON.stringify(e)===JSON.stringify(current.entries[i])),"Catalog is append-only");
 return true;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 try{const a=JSON.parse(readFileSync(process.argv[2],"utf8"));if(process.argv[3])validateAppend(a,JSON.parse(readFileSync(process.argv[3],"utf8")));else validateCatalog(a);console.log("CATALOG_PASS")}
 catch(e){console.error(e.message);process.exitCode=1}
}
