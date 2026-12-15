// Private, read-only PostZen collection. No raw responses or credentials leave memory.
import { pathToFileURL } from "node:url";
const TARGETS = {instagram:"p.a.slinkin",telegram:"yoursanctuary_ru"};
const FIELDS = ["views","impressions","reach","likes","reactions","comments","shares","saves","clicks","firstSwipes"];
const IG_FIELDS = new Set(["views","impressions","reach","likes","comments","shares","saves"]);
const validDate = x => typeof x==="string" && Number.isFinite(Date.parse(x));
const count = x => Number.isSafeInteger(x)&&x>=0?x:null;
const textId = x => typeof x==="string"&&/^[A-Za-z0-9_-]{1,180}$/.test(x)?x:null;
const name = x => typeof x==="string"?x.trim().replace(/^@/,"").toLowerCase():"";
function publicIdentity(platform,s){
  if(typeof s!=="string")return null;
  let u;try{u=new URL(s)}catch{return null}
  if(u.protocol!=="https:"||u.username||u.password||u.port)return null;
  if(platform==="instagram"&&["instagram.com","www.instagram.com"].includes(u.hostname)){
    const m=u.pathname.match(/^\/(p|reel)\/([A-Za-z0-9_-]+)\/?$/);
    if(m)return {id:"instagram:"+m[2],url:"https://www.instagram.com/"+m[1]+"/"+m[2]+"/",reel:m[1]==="reel"};
  }
  if(platform==="telegram"&&u.hostname==="t.me"){
    const m=u.pathname.match(/^\/yoursanctuary_ru\/(\d+)\/?$/);
    if(m)return {id:"telegram:"+m[1],url:"https://t.me/yoursanctuary_ru/"+m[1]};
  }
  return null;
}
function formatOf(platform,ident,p,t){
  if(ident.reel)return "reel";
  const typ=t?.settings?.postType??t?.mediaType??p?.mediaType??p?.postType;
  if(typ==="reel")return "reel";
  if(["carousel","album"].includes(typ))return "carousel";
  if(["image","photo"].includes(typ))return "image";
  if(["video"].includes(typ))return "video";
  if(Array.isArray(p?.mediaItems)){
    if(!p.mediaItems.length)return "text";
    if(p.mediaItems.length>1)return "carousel";
    const m=p.mediaItems[0]?.type??p.mediaItems[0]?.mimeType??p.mediaItems[0]?.contentType;
    if(typeof m==="string"&&/^(image|photo)(\/|$)/.test(m))return "image";
    if(typeof m==="string"&&/^video(\/|$)/.test(m))return "video";
  }
  // Unknown formats must not be compared with each other.
  return "unknown:"+ident.id;
}
function selectedTarget(post,platform,accountId){
  const targets=Array.isArray(post?.platforms)?post.platforms:[];
  return targets.find(t=>t?.platform===platform&&(t.accountId===accountId||t.accountId?._id===accountId||t.accountId?.id===accountId)&&t.status==="published");
}
function publishedRow(p,t,platform,observedAt){
  const ident=publicIdentity(platform,t.platformPostUrl??t.permalink);
  const publishedAt=t.publishedAt??p.publishedAt;
  if(!ident||!validDate(publishedAt)||Date.parse(publishedAt)>Date.parse(observedAt))return null;
  return {id:ident.id,platform,format:formatOf(platform,ident,p,t),publicUrl:ident.url,publishedAt:new Date(publishedAt).toISOString(),metrics:Object.fromEntries(FIELDS.map(f=>[f,null]))};
}
function analyticsFor(row,accountId,platform){
  if(!row||row.platform&&row.platform!==platform)return null;
  if(row.accountId&&row.accountId!==accountId&&row.accountId?._id!==accountId&&row.accountId?.id!==accountId)return null;
  if(Array.isArray(row.platformAnalytics)&&row.platformAnalytics.length){
    const specific=row.platformAnalytics.filter(t=>t.platform===platform&&(!t.accountId||t.accountId===accountId||t.accountId?._id===accountId||t.accountId?.id===accountId));
    if(specific.length!==1)return null;
    return specific[0]?.analytics??null;
  }
  return row.analytics??null;
}
export async function collect(get,observedAt,hasKey=true){
  const out={schemaVersion:1,observedAt,checks:{},posts:[]};
  const check=(p,result,reason,extra={})=>{out.checks[p]={result,reason,...extra}};
  if(!hasKey){for(const p of Object.keys(TARGETS))check(p,"unavailable","missing_readonly_key");return out;}
  const accounts=await get("accounts");
  if(accounts.code!==200||!Array.isArray(accounts.data?.accounts)){
    for(const p of Object.keys(TARGETS))check(p,"unavailable","accounts_http_"+accounts.code);return out;
  }
  for(const [platform,username] of Object.entries(TARGETS)){
    const matches=accounts.data.accounts.filter(a=>a.platform===platform&&(name(a.username)===username||name(a.displayName)===username));
    if(matches.length!==1){check(platform,"unavailable","account_not_unique");continue;}
    const a=matches[0],accountId=textId(a._id??a.id);
    if(a.status!=="connected"||!accountId){check(platform,"unavailable",["needsReauth","needs_reauth","disconnected"].includes(a.status)?a.status:"account_not_connected");continue;}
    const rows=[],idMap=new Map();
    let failure=null;
    for(let page=1;page<=4;page++){
      const r=await get("posts",{accountId,limit:"50",page:String(page)});
      if(r.code!==200||!Array.isArray(r.data?.posts)){failure="posts_http_"+r.code;break}
      for(const p of r.data.posts){
        const t=selectedTarget(p,platform,accountId);
        if(!t)continue;
        const row=publishedRow(p,t,platform,observedAt);
        if(!row||idMap.has(row.id))continue;
        const rawId=textId(p._id??p.id);
        if(rawId)idMap.set(rawId,row);
        idMap.set(row.id,row);rows.push(row);
      }
      if(r.data.posts.length<50)break;
      if(page===4)failure="bounded_page_limit";
    }
    if(platform==="telegram"){
      out.posts.push(...rows);
      check(platform,"unavailable","telegram_bot_api_no_post_metrics",{publicPosts:rows.length,connection:"connected"});continue;
    }
    let metricRows=0;
    const seen=new Set();
    for(let page=1;page<=4;page++){
      const r=await get("analytics",{platform,accountId,limit:"50",page:String(page)});
      if(r.code!==200||!Array.isArray(r.data?.posts)){failure="analytics_http_"+r.code;break;}
      for(const p of r.data.posts){
        const target=Array.isArray(p.platforms)?selectedTarget(p,platform,accountId):null;
        const ident=publicIdentity(platform,target?.platformPostUrl??p.platformPostUrl??p.permalink);
        const providerId=textId(p.postId??p._id??p.id);
        const row=(ident&&idMap.get(ident.id))||(providerId&&idMap.get(providerId));
        if(!row||seen.has(row.id))continue;
        const m=analyticsFor(p,accountId,platform);if(!m)continue;
        for(const f of FIELDS) row.metrics[f]=IG_FIELDS.has(f)?count(m[f]):null;
        if(Object.values(row.metrics).some(v=>v!==null)){seen.add(row.id);metricRows++}
      }
      if(r.data.posts.length<50)break;
      if(page===4)failure="bounded_page_limit";
    }
    out.posts.push(...rows);
    check(platform,metricRows?"verified":failure?"unavailable":"no_new_data",failure??(metricRows?"verified_account_scoped_post_metrics":"no_identifiable_metric_rows"),{publicPosts:rows.length,metricRows,connection:"connected"});
  }
  return out;
}
async function main(){
  const key=process.env.POSTZEN_ANALYTICS_READONLY_KEY;
  const fetchGet=async(endpoint,params={})=>{
    if(!["accounts","posts","analytics"].includes(endpoint))return {code:0};
    const url=new URL("https://api.postzen.dev/v1/"+endpoint);
    for(const [k,v] of Object.entries(params))url.searchParams.set(k,v);
    try{
      const r=await fetch(url,{method:"GET",headers:{Authorization:"Bearer "+key,Accept:"application/json"},redirect:"error",signal:AbortSignal.timeout(30000)});
      if(r.status!==200)return {code:r.status};
      try{return {code:200,data:await r.json()}}catch{return {code:0}}
    }catch{return {code:0}}
  };
  try{const report=await collect(fetchGet,new Date().toISOString(),!!key);console.log("YS_POST_ANALYTICS "+JSON.stringify(report));}
  catch{console.log("YS_POST_ANALYTICS_FAILED collector_error");process.exitCode=1;}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)await main();
