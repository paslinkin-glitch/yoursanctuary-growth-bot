import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const fields=["views","impressions","reach","likes","reactions","comments","shares","saves","clicks","firstSwipes"];
const validCount=v=>v===null||v===undefined||(Number.isSafeInteger(v)&&v>=0);
const timestamp=v=>typeof v==="string"&&Number.isFinite(Date.parse(v));
const required=(p,m)=>{if(!p)throw new Error(m)};
const safeSource=s=>s&&typeof s.url==="string"&&/^https:\/\//.test(s.url)&&typeof s.kind==="string"&&s.kind.length>0;
const value=(m,k)=>m?.[k]??null;
function counts(m){
 required(m&&typeof m==="object"&&!Array.isArray(m),"metrics object required");
 return Object.fromEntries(fields.map(k=>{const v=value(m,k);required(validCount(v),"invalid metric "+k);return [k,v]}));
}
function ratio(n,d){return n===null||d===null||d===0?null:+(100*n/d).toFixed(2)}
function interactions(platform,m){
 const keys=platform==="instagram"?["likes","comments","shares","saves"]:platform==="telegram"?["reactions","comments","shares"]:[];
 return keys.length&&keys.every(k=>m[k]!==null)?keys.reduce((a,k)=>a+m[k],0):null;
}
const horizon=hours=>hours>=18&&hours<=30?"24h":hours>=60&&hours<=84?"72h":hours>=144&&hours<=192?"7d":null;
export function summarize(data,asOf){
 required(data?.schemaVersion===1&&Array.isArray(data.posts)&&Array.isArray(data.aggregateObservations),"invalid register");
 required(timestamp(asOf),"asOf timestamp required");
 const now=Date.parse(asOf),seen=new Set(),rows=[],comparisons=new Map();
 for(const post of data.posts){
  required(typeof post.id==="string"&&post.id.trim()&&!seen.has(post.id),"missing or duplicate post identity");seen.add(post.id);
  required(["instagram","telegram"].includes(post.platform)&&typeof post.format==="string"&&post.format.trim(),"invalid platform or format");
  required(typeof post.publicUrl==="string"&&/^https:\/\//.test(post.publicUrl)&&timestamp(post.publishedAt)&&Date.parse(post.publishedAt)<=now,"verified public link and publishedAt required");
  required(safeSource(post.publicationSource),"publication source required");
  required(Array.isArray(post.observations),"observations must be array");
  const dates=new Set(),valid=[];
  for(const o of post.observations){
   required(timestamp(o.observedAt)&&!dates.has(o.observedAt)&&safeSource(o.source),"duplicate or invalid observation");
   dates.add(o.observedAt);
   const time=Date.parse(o.observedAt),hours=(time-Date.parse(post.publishedAt))/3600000;
   required(hours>=0&&time<=now,"observation precedes publication or is in future");
   const metrics=counts(o.metrics),n=interactions(post.platform,metrics),denominator=post.platform==="instagram"?"reach":"views";
   valid.push({observedAt:o.observedAt,ageHours:+hours.toFixed(1),horizon:horizon(hours),metrics,interactions:n,engagementRate:ratio(n,metrics[denominator]),denominator,source:o.source});
  }
  valid.sort((a,b)=>Date.parse(a.observedAt)-Date.parse(b.observedAt));
  rows.push({id:post.id,platform:post.platform,format:post.format,topic:post.topic??null,publicUrl:post.publicUrl,publishedAt:post.publishedAt,latest:valid.at(-1)??null});
  for(const h of ["24h","72h","7d"]){
   const target={"24h":24,"72h":72,"7d":168}[h];
   const selected=valid.filter(o=>o.horizon===h).sort((a,b)=>Math.abs(a.ageHours-target)-Math.abs(b.ageHours-target))[0];
   if(!selected)continue;
   const key=post.platform+"|"+post.format+"|"+h;
   const group=comparisons.get(key)??[];
   group.push({id:post.id,views:selected.metrics.views,engagementRate:selected.engagementRate});
   comparisons.set(key,group);
  }
 }
 const aggregates=data.aggregateObservations.map(o=>{
  required(timestamp(o.observedAt)&&Date.parse(o.observedAt)<=now&&safeSource(o.source),"invalid aggregate observation");
  required(Number.isSafeInteger(o.postCount)&&o.postCount>=0,"invalid aggregate post count");
  return {...o,metrics:counts(o.metrics),ageDays:Math.floor((now-Date.parse(o.observedAt))/86400000)};
 }).sort((a,b)=>Date.parse(a.observedAt)-Date.parse(b.observedAt));
 return {asOf,trackedPosts:rows.length,postsWithMetrics:rows.filter(r=>r.latest&&fields.some(k=>r.latest.metrics[k]!==null)).length,posts:rows,aggregates,comparableGroups:[...comparisons.entries()].filter(([,x])=>x.length>=2).map(([key,x])=>({group:key,sampleSize:x.length,posts:x})),limitations:data.limitations??[]};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
 try{required(process.argv.length===4,"Usage: node agent/post-analytics.mjs state/post-analytics.json ISO-observation-time");console.log(JSON.stringify(summarize(JSON.parse(readFileSync(process.argv[2],"utf8")),process.argv[3]),null,2))}
 catch(e){console.error("Post analytics invalid: "+e.message);process.exitCode=1}
}
