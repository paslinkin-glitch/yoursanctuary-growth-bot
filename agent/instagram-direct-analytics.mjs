// Staged read-only Instagram Login collector. No account mutations or raw API logging.
import {pathToFileURL} from "node:url";
const ACCOUNT="p.a.slinkin", VERSION="v27.0", MAX_MEDIA=50;
const FIELDS=["views","impressions","reach","likes","reactions","comments","shares","saves","clicks","firstSwipes"];
const MAPPING={views:"views",reach:"reach",likes:"likes",comments:"comments",shares:"shares",saved:"saves"};
const numericId=x=>typeof x==="string"&&/^\d{1,40}$/.test(x);
const count=x=>Number.isSafeInteger(x)&&x>=0?x:null;
const normalize=x=>typeof x==="string"?x.trim().replace(/^@/,"").toLowerCase():"";
const date=x=>typeof x==="string"&&Number.isFinite(Date.parse(x));
function identity(url){
  let u;try{u=new URL(url)}catch{return null}
  if(u.protocol!=="https:"||u.username||u.password||u.port||!["instagram.com","www.instagram.com"].includes(u.hostname))return null;
  const m=u.pathname.match(/^\/(p|reel)\/([A-Za-z0-9_-]+)\/?$/);
  return m?{id:"instagram:"+m[2],publicUrl:"https://www.instagram.com/"+m[1]+"/"+m[2]+"/",reel:m[1]==="reel"}:null;
}
function format(m,id){
  if(id.reel||m.media_product_type==="REELS")return "reel";
  return ({IMAGE:"image",VIDEO:"video",CAROUSEL_ALBUM:"carousel"})[m.media_type]??("unknown:"+id.id);
}
function reason(r){
  if(r.apiCode===190||r.status===401)return "token_invalid_or_expired";
  if(r.status===403||[10,200].includes(r.apiCode))return "insights_permission_or_access_denied";
  if(r.status===429||[4,17,32,613].includes(r.apiCode))return "rate_limited";
  return "http_"+r.status;
}
function metricValue(metric){
  if(metric?.period!=="lifetime")return null;
  if(Array.isArray(metric.values)&&metric.values.length===1)return count(metric.values[0]?.value);
  if(metric.total_value&&!metric.total_value.breakdowns?.length)return count(metric.total_value.value);
  return null;
}
function reelValue(metric){
  if(metric?.period!=="lifetime"||metric.values?.length!==1)return null;
  const value=metric.values[0]?.value;
  if(typeof value!=="number"||!Number.isFinite(value)||value<0)return null;
  if(metric.name==="reels_skip_rate"&&value>100)return null;
  return value;
}
export async function collect(get,observedAt,hasKey=true){
  const report={schemaVersion:1,source:"instagram_graph_api",apiVersion:VERSION,observedAt,checks:{instagram:{}},posts:[]};
  const finish=(result,why,extra={})=>{report.checks.instagram={result,reason:why,...extra};return report};
  if(!hasKey)return finish("unavailable","missing_instagram_insights_token");
  const a=await get("me",{fields:"user_id,username"});
  if(a.status!==200)return finish("unavailable",reason(a));
  if(normalize(a.data?.username)!==ACCOUNT)return finish("unavailable","account_identity_mismatch");
  const accountId=a.data?.user_id??a.data?.id;
  if(!numericId(accountId))return finish("unavailable","account_identity_missing");
  const media=[],seen=new Set();let after=null,coverage="complete_returned_pages",failure=null,optionalErrors=0,metricRows=0,coreErrors=0;
  for(let page=0;page<3&&media.length<MAX_MEDIA;page++){
    const r=await get(accountId+"/media",{fields:"id,media_type,media_product_type,permalink,timestamp",limit:"25",...(after?{after}:{})});
    if(r.status!==200||!Array.isArray(r.data?.data)){failure=r.status===200?"invalid_media_response":reason(r);break}
    for(const m of r.data.data){
      if(media.length>=MAX_MEDIA){coverage="bounded";break}
      if(!numericId(m.id)||!["FEED","REELS"].includes(m.media_product_type)||!date(m.timestamp)||Date.parse(m.timestamp)>Date.parse(observedAt))continue;
      const ident=identity(m.permalink);
      if(!ident||seen.has(ident.id))continue;
      seen.add(ident.id);media.push({rawId:m.id,id:ident.id,publicUrl:ident.publicUrl,platform:"instagram",format:format(m,ident),publishedAt:new Date(m.timestamp).toISOString()});
    }
    if(!r.data.paging?.next)break;
    const next=r.data.paging?.cursors?.after;
    if(typeof next!=="string"||next.length>2048||!next||next===after){coverage="pagination_incomplete";break}
    if(page===2||media.length>=MAX_MEDIA){coverage="bounded";break}
    after=next;
  }
  if(!media.length&&failure)return finish("unavailable",failure,{connection:"verified",publicPosts:0,metricRows:0});
  for(const {rawId,...row} of media){
    row.metrics=Object.fromEntries(FIELDS.map(f=>[f,null]));
    report.posts.push(row);
    if(failure)continue;
    const r=await get(rawId+"/insights",{metric:Object.keys(MAPPING).join(",")});
    if(r.status!==200||!Array.isArray(r.data?.data)){
      coreErrors++;const err=reason(r);if(["token_invalid_or_expired","insights_permission_or_access_denied","rate_limited"].includes(err))failure=err;
      continue;
    }
    for(const m of r.data.data){
      if(Object.hasOwn(MAPPING,m.name))row.metrics[MAPPING[m.name]]=metricValue(m);
    }
    if(Object.values(row.metrics).some(x=>x!==null))metricRows++;
    if(row.format==="reel"){
      const x=await get(rawId+"/insights",{metric:"ig_reels_avg_watch_time,ig_reels_video_view_total_time,reels_skip_rate"});
      if(x.status===200&&Array.isArray(x.data?.data)){
        row.reelInsights=Object.fromEntries(["ig_reels_avg_watch_time","ig_reels_video_view_total_time","reels_skip_rate"].map(f=>[f,reelValue(x.data.data.find(m=>m.name===f))]));
      }else{
        optionalErrors++;const err=reason(x);if(["token_invalid_or_expired","rate_limited"].includes(err))failure=err;
      }
    }
  }
  return finish(metricRows?"verified":failure||coreErrors?"unavailable":"no_new_data",failure??(metricRows?"verified_direct_media_insights":coreErrors?"media_insights_request_failed":"empty_verified_metrics"),{connection:"verified",publicPosts:media.length,metricRows,coreErrors,optionalErrors,coverage});
}
async function main(){
  const token=process.env.INSTAGRAM_INSIGHTS_READONLY_TOKEN;
  const get=async(path,params)=>{
    if(!/^(me|\d{1,40}\/(media|insights))$/.test(path))return {status:0};
    try{
      const url=new URL("https://graph.instagram.com/"+VERSION+"/"+path);
      for(const [k,v] of Object.entries(params))url.searchParams.set(k,v);
      url.searchParams.set("access_token",token);
      const r=await fetch(url,{method:"GET",headers:{Accept:"application/json"},redirect:"error",signal:AbortSignal.timeout(12000)});
      const data=await r.json().catch(()=>null);
      return r.ok&&!data?.error?{status:r.status,data}:{status:r.ok?400:r.status,apiCode:Number.isInteger(data?.error?.code)?data.error.code:null};
    }catch{return {status:0}}
  };
  try{console.log("YS_INSTAGRAM_DIRECT "+JSON.stringify(await collect(get,new Date().toISOString(),!!token)))}
  catch{console.log("YS_INSTAGRAM_DIRECT_FAILED collector_error");process.exitCode=1}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)await main();
