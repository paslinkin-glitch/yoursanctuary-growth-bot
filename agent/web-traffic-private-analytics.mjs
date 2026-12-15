// PRIVATE pilot: aggregate traffic only. No raw user records, goals, account changes or publication.
import {pathToFileURL} from "node:url";
import {createSign} from "node:crypto";
const HOSTS=["yoursanctuary.ru","www.yoursanctuary.ru"];
const METRIKA_COUNTER="115057699";
const GA_SCOPE="https://www.googleapis.com/auth/analytics.readonly";
const GA_URL="https://analyticsdata.googleapis.com";
const GOOGLE_TOKEN_URL="https://oauth2.googleapis.com/token";
const METRIKA_URL="https://api-metrika.yandex.net/stat/v1/data";
const safeInt=x=>typeof x==="number"&&Number.isSafeInteger(x)&&x>=0?x:typeof x==="string"&&/^\d+$/.test(x)&&Number.isSafeInteger(Number(x))?Number(x):null;
const safeRate=x=>typeof x==="number"&&Number.isFinite(x)&&x>=0&&x<=100?x:null;
const gaMetrics=["totalUsers","sessions","screenPageViews"];
const ymMetrics=["ym:s:users","ym:s:visits","ym:s:pageviews"];
const gaChannels=new Set(["Direct","Organic Search","Organic Social","Referral","Organic Video","Email","Paid Search","Paid Social","Paid Video","Display","Unassigned","Other","Cross-network","Organic Shopping","Paid Shopping","Mobile Push Notifications","SMS","Audio","Paid Other","Affiliates"]);
const ymChannels=new Set(["direct","organic","referral","social","ad","internal","email","messenger","recommend","qrcode","undefined"]);
const yandexFilter="ym:s:startURLDomain=.('yoursanctuary.ru','www.yoursanctuary.ru')";
const errorReason=status=>status===401?"token_invalid_or_expired":status===403?"access_denied_or_api_disabled":status===429?"rate_limit":status===402?"payment_required":status===0?"connection_or_response_error":"http_"+status;
function dateWindow(at){
 const part=Object.fromEntries(new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Vladivostok",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date(at)).map(p=>[p.type,p.value]));
 const midnight=Date.parse(part.year+"-"+part.month+"-"+part.day+"T00:00:00Z");
 const day=offset=>new Date(midnight-offset*86400000).toISOString().slice(0,10);
 return {startDate:day(7),endDate:day(1),referenceTimezone:"Asia/Vladivostok"};
}
function gaRequest(w,channels=false){
 return {dateRanges:[{startDate:w.startDate,endDate:w.endDate}],metrics:gaMetrics.map(name=>({name})),dimensionFilter:{orGroup:{expressions:HOSTS.map(value=>({filter:{fieldName:"hostName",stringFilter:{matchType:"EXACT",value,caseSensitive:false}}}))}},...(channels?{dimensions:[{name:"sessionDefaultChannelGroup"}],limit:50}:{}),keepEmptyRows:false};
}
const values=(m,keys)=>Object.fromEntries(keys.map((k,i)=>[k,safeInt(m?.[i]?.value??m?.[i])]));
function totalsPresent(m){return Object.values(m).some(v=>v!==null)}
function gaMetadata(data){
 const tz=data?.metadata?.timeZone;
 return {propertyTimezone:typeof tz==="string"&&/^[A-Za-z_+/-]{1,80}$/.test(tz)?tz:null,subjectToThresholding:data?.metadata?.subjectToThresholding===true,dataLossFromOtherRow:data?.metadata?.dataLossFromOtherRow===true};
}
function gaChannelRows(rows){
 return (rows??[]).filter(r=>Array.isArray(r.metricValues)).map(r=>({channel:gaChannels.has(r.dimensionValues?.[0]?.value)?r.dimensionValues[0].value:"Other/unknown",metrics:values(r.metricValues,gaMetrics)}));
}
function ymChannelRows(rows){
 return (rows??[]).filter(r=>Array.isArray(r.metrics)).map(r=>({channel:ymChannels.has(r.dimensions?.[0]?.id)?r.dimensions[0].id:"other/unknown",metrics:values(r.metrics,["users","visits","pageviews"])}));
}
export async function collect(get,config,observedAt){
 const window=dateWindow(observedAt),out={schemaVersion:1,observedAt,window,siteHosts:HOSTS,checks:{},sources:{}};
 const status=(key,result,reason)=>{out.checks[key]={result,reason}};
 if(!config.gaConfigured)status("googleAnalytics","unavailable","missing_ga4_readonly_credentials_or_property_id");
 else {
  const a=await get("gaTotals",gaRequest(window));
  if(a.status!==200)status("googleAnalytics","unavailable",errorReason(a.status));
  else{
   const totals=values(a.data?.rows?.[0]?.metricValues,gaMetrics);
   if(!totalsPresent(totals))status("googleAnalytics","no_new_data","empty_host_filtered_report");
   else{
    const g={scope:"hostname_filtered",totals,...gaMetadata(a.data),channels:null,channelsStatus:"unavailable"};
    out.sources.googleAnalytics=g;
    status("googleAnalytics","verified","host_filtered_aggregate_report");
    const b=await get("gaChannels",gaRequest(window,true));
    if(b.status===200&&Array.isArray(b.data?.rows)){g.channels=gaChannelRows(b.data.rows);g.channelsStatus="verified";g.channelsMetadata=gaMetadata(b.data);}
    else g.channelsStatus=b.status===200?"no_new_data":errorReason(b.status);
   }
  }
 }
 if(!config.ymConfigured)status("yandexMetrika","unavailable","missing_yandex_metrika_readonly_token");
 else {
  const params={ids:METRIKA_COUNTER,date1:window.startDate,date2:window.endDate,metrics:ymMetrics.join(","),filters:yandexFilter,accuracy:"full",limit:"50",lang:"en"};
  const a=await get("ymTotals",params);
  if(a.status!==200){status("yandexMetrika","unavailable",errorReason(a.status));if(a.diagnostic)out.checks.yandexMetrika.diagnostic=a.diagnostic;}
  else{
   // Totals are provider-reported distinct users, never a sum of per-channel users.
   const totals=values(a.data?.totals,["users","visits","pageviews"]);
   if(!totalsPresent(totals))status("yandexMetrika","no_new_data","empty_counter_report");
   else{
    const y={scope:"landing_hostname_filtered",totals,sampled:typeof a.data.sampled==="boolean"?a.data.sampled:null,sampleShare:typeof a.data.sample_share==="number"&&a.data.sample_share>=0&&a.data.sample_share<=1?a.data.sample_share:null,timezone:null,channels:null,channelsStatus:"unavailable"};
    out.sources.yandexMetrika=y;
    status("yandexMetrika","verified","counter_aggregate_report");
    const b=await get("ymChannels",{...params,dimensions:"ym:s:lastTrafficSource"});
    if(b.status===200&&Array.isArray(b.data?.data)){y.channels=ymChannelRows(b.data.data);y.channelsStatus="verified";y.channelsSampled=typeof b.data.sampled==="boolean"?b.data.sampled:null;}
    else y.channelsStatus=b.status===200?"no_new_data":errorReason(b.status);
   }
  }
 }
 return out;
}
function signAssertion(credentials,now){
 const header=Buffer.from(JSON.stringify({alg:"RS256",typ:"JWT"})).toString("base64url");
 const body=Buffer.from(JSON.stringify({iss:credentials.client_email,scope:GA_SCOPE,aud:GOOGLE_TOKEN_URL,iat:now,exp:now+3300})).toString("base64url");
 const unsigned=header+"."+body;
 const signature=createSign("RSA-SHA256").update(unsigned).end().sign(credentials.private_key).toString("base64url");
 return unsigned+"."+signature;
}
async function main(){
 const gaId=process.env.GA4_PROPERTY_ID??"",gaJson=process.env.GA4_READONLY_SERVICE_ACCOUNT_JSON,ymToken=process.env.YANDEX_METRIKA_READONLY_TOKEN;
 const gaConfigured=!!gaJson&&/^\d{5,20}$/.test(gaId);
 let gaToken=null,gaAuthAttempted=false,gaAuthStatus=0;
 async function read(url,opts){
  try{
   const r=await fetch(url,{...opts,redirect:"error",signal:AbortSignal.timeout(20000)});
   if(!r.ok){
    const failure={status:r.status};
    if(r.status===400&&new URL(url).hostname==="api-metrika.yandex.net"){
     // Return only fixed categories, not provider messages, URLs, user data or credentials.
     try{
      const body=await r.json();
      const msg=JSON.stringify(Array.isArray(body?.errors)?body.errors:[]).toLowerCase();
      const terms=[["counter_id",/counter|\bids\b|сч[её]тчик/],["filter",/filter|фильтр/],["dimension",/dimension|группиров/],["metric",/\bmetrics?\b|метрик/],["date",/\bdate[12]?\b|дат[аеуы]/],["accuracy",/accuracy|точност/],["language",/\blang\b|язык/]];
      failure.diagnostic=terms.filter(([,pattern])=>pattern.test(msg)).map(([name])=>name);
     }catch{}
    }
    return failure;
   }
   try{return {status:r.status,data:await r.json()}}catch{return {status:0}}
  }catch{return {status:0}}
 }
 async function gaAuth(){
  if(gaAuthAttempted)return gaAuthStatus;gaAuthAttempted=true;
  try{
   const credentials=JSON.parse(gaJson);
   if(credentials.type!=="service_account"||typeof credentials.client_email!=="string"||!credentials.client_email.endsWith(".gserviceaccount.com")||typeof credentials.private_key!=="string")return gaAuthStatus=400;
   const jwt=signAssertion(credentials,Math.floor(Date.now()/1000));
   const r=await read(GOOGLE_TOKEN_URL,{method:"POST",headers:{"content-type":"application/x-www-form-urlencoded"},body:new URLSearchParams({grant_type:"urn:ietf:params:oauth:grant-type:jwt-bearer",assertion:jwt})});
   if(r.status!==200||typeof r.data?.access_token!=="string")return gaAuthStatus=r.status===200?0:r.status;
   gaToken=r.data.access_token;return gaAuthStatus=200;
  }catch{return gaAuthStatus=400}
 }
 async function get(endpoint,params){
  if(["gaTotals","gaChannels"].includes(endpoint)){
   const auth=await gaAuth();if(auth!==200)return {status:auth};
   return read(GA_URL+"/v1beta/properties/"+gaId+":runReport",{method:"POST",headers:{authorization:"Bearer "+gaToken,"content-type":"application/json"},body:JSON.stringify(params)});
  }
  if(["ymTotals","ymChannels"].includes(endpoint)){
   const url=new URL(METRIKA_URL);for(const [k,v] of Object.entries(params))url.searchParams.set(k,v);
   return read(url,{method:"GET",headers:{Authorization:"OAuth "+ymToken,Accept:"application/json"}});
  }
  return {status:0};
 }
 try{const result=await collect(get,{gaConfigured,ymConfigured:!!ymToken},new Date().toISOString());console.log("YS_WEB_TRAFFIC "+JSON.stringify(result))}
 catch{console.log("YS_WEB_TRAFFIC_FAILED collector_error");process.exitCode=1}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)await main();
