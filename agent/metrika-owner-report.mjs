import {appendFileSync} from 'node:fs';
const token=process.env.YANDEX_METRIKA_READONLY_TOKEN;
if(!token){ console.log('YS_METRIKA_OWNER '+JSON.stringify({identity:{status:'unavailable'},periods:{},error:'missing_readonly_token'})); process.exit(1); }
const origin='https://api-metrika.yandex.net', id='115057699';
const result={counter:id,checkedAt:new Date().toISOString(),management:{},periods:{}};
const safeText=x=>typeof x==='string'?x.replace(/[\r\n\t|]/g,' ').slice(0,100):null;
const number=x=>typeof x==='number'&&Number.isFinite(x)?x:null;
async function get(path,params={}){
  try {
    const url=new URL(path,origin);
    for(const [k,v] of Object.entries(params))url.searchParams.set(k,v);
    const r=await fetch(url,{method:'GET',headers:{Authorization:'OAuth '+token,Accept:'application/json'},redirect:'error',signal:AbortSignal.timeout(15000)});
    if(!r.ok)return {status:r.status};
    return {status:r.status,data:await r.json()};
  }catch{return {status:0}}
}
const base='/management/v1/counter/'+id;
const [c,g,f]=await Promise.all([get(base),get(base+'/goals'),get(base+'/filters')]);
const ct=c.data?.counter;
result.management.counter={status:c.status,info:ct?{id:ct.id,name:safeText(ct.name),site:safeText(ct.site),status:safeText(ct.status),permission:safeText(ct.permission),timeZone:safeText(ct.time_zone_name),webvisor:ct.code_options?.webvisor??null,filterRobots:ct.filter_robots??null}:null};
result.management.goals={status:g.status,items:Array.isArray(g.data?.goals)?g.data.goals.map(x=>({id:x.id,name:safeText(x.name),type:safeText(x.type),isRetargeting:x.is_retargeting??null})):null};
result.management.filters={status:f.status,items:Array.isArray(f.data?.filters)?f.data.filters.map(x=>({id:x.id,attr:safeText(x.attr),type:safeText(x.type),action:safeText(x.action),status:safeText(x.status)})):null};
const tz=ct?.time_zone_name||'Asia/Vladivostok'; 
let parts;
try {parts=new Intl.DateTimeFormat('en-CA',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());}catch{parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Vladivostok',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());}
const p=Object.fromEntries(parts.map(x=>[x.type,x.value]));
const day=n=>new Date(Date.parse(p.year+'-'+p.month+'-'+p.day+'T00:00:00Z')-n*86400000).toISOString().slice(0,10);
const host="ym:s:startURLDomain=.('yoursanctuary.ru','www.yoursanctuary.ru')";
// Private opt-in markers only. No city, IP, device fingerprint or guessed identity.
const marks={owner:'ys_internal=owner_a48f71c9d03b2e65',test:'ys_internal=test_f61e902b7c48a35d'};
const human="ym:s:isRobot=='No'";
const markerFilter=Object.values(marks).map(v=>"ym:s:startURL!@'"+v+"'").join(" AND ");
const idSet=new Set();
result.identity={lookbackDays:365,owner:{},test:{},status:'unavailable'};
for(const [kind,mark] of Object.entries(marks)){
  const r=await get('/stat/v1/data',{ids:id,date1:day(365),date2:day(0),metrics:'ym:s:visits',dimensions:'ym:s:clientID',filters:host+" AND ym:s:startURL=@'"+mark+"'",accuracy:'full',limit:'1000',lang:'en'});
  const rows=Array.isArray(r.data?.data)?r.data.data:null;
  const ids=new Set();
  let invalid=0;
  for(const row of rows||[]){
    const d=row.dimensions?.[0];
    const candidate=[d?.id,d?.name].find(x=>typeof x==='string'&&/^\d{1,20}$/.test(x));
    if(candidate){ids.add(candidate);idSet.add(candidate);}else invalid++;
  }
  const complete=r.status===200&&rows!==null&&r.data?.sampled===false&&invalid===0&&rows.length<1000&&!(typeof r.data?.total_rows==='number'&&r.data.total_rows>rows.length);
  result.identity[kind]={http:r.status,identifiedBrowserCount:ids.size,complete,unusableRows:invalid,markedVisits:Array.isArray(r.data?.totals)?number(r.data.totals[0]):null};
}
const identityComplete=Object.values(marks).every((_,i)=>result.identity[Object.keys(marks)[i]].complete);
result.identity.status=!identityComplete?'lookup_incomplete':result.identity.owner.identifiedBrowserCount===0?'owner_unidentified':'identified_devices_only';
const exclusionIds=[...idSet];
const canExcludeIds=exclusionIds.length<=100&&identityComplete;
if(!canExcludeIds)result.identity.status='lookup_incomplete';
const externalFilter=human+" AND "+markerFilter+(canExcludeIds&&exclusionIds.length?" AND ym:s:clientID!.("+exclusionIds.map(x=>"'"+x+"'").join(",")+")":"");
result.identity.idExclusionApplied=canExcludeIds&&exclusionIds.length>0;
const metrics='ym:s:users,ym:s:visits,ym:s:pageviews,ym:s:avgVisitDurationSeconds,ym:s:bounceRate';
const groups={sources:'ym:s:lastTrafficSource',countries:'ym:s:regionCountry',cities:'ym:s:regionCity',devices:'ym:s:deviceCategory',os:'ym:s:operatingSystemRoot',newReturning:'ym:s:isNewUser',robots:'ym:s:isRobot'};
function summarize(r,dim){
  const d=r.data;
  return {status:r.status,sampled:d?.sampled??null,sampleShare:d?.sample_share??null,totals:Array.isArray(d?.totals)?d.totals.map(number):null,rows:dim&&Array.isArray(d?.data)?d.data.slice(0,20).map(x=>({label:safeText(x.dimensions?.[0]?.name)||safeText(x.dimensions?.[0]?.id)||'—',metrics:x.metrics.map(number)})):null};
}
async function report(params,dim,extraFilter){
  const query={...params,metrics,...(dim?{dimensions:dim}:{}),...(extraFilter?{filters:host+' AND '+extraFilter}:{})};
  return summarize(await get('/stat/v1/data',query),dim);
}
for(const n of [1,7,30]){
  const params={ids:id,date1:day(n),date2:day(1),filters:host,accuracy:'full',limit:'20',lang:'ru'};
  const period={date1:params.date1,date2:params.date2,referenceTimezone:tz,all:await report(params)};
  period.humans=await report(params,null,"ym:s:isRobot=='No'");
  period.externalCandidate=await report(params,null,externalFilter);
  period.ownerMarked=await report(params,null,human+" AND ym:s:startURL=@'"+marks.owner+"'");
  period.testMarked=await report(params,null,human+" AND ym:s:startURL=@'"+marks.test+"'");
  for(const [key,dim] of Object.entries(groups))period[key]=await report(params,dim,key==='robots'?null:externalFilter);
  result.periods[n]=period;
}
console.log('YS_METRIKA_OWNER '+JSON.stringify(result));
const fmt=a=>Array.isArray(a)?a.map(x=>x===null?'—':Math.round(x*100)/100).join(' | '):'нет данных';
const lines=['# Твое пространство — аудитория','Счетчик '+id,'Данные по домену yoursanctuary.ru. Основной показатель — кандидаты во внешнюю аудиторию после исключения классифицированных роботов, точных служебных меток и выявленных ClientID. Непромаркированные устройства владельца могут оставаться.',''];
lines.push('Идентификация владельца: '+result.identity.status,'Отмеченных браузеров владельца: '+result.identity.owner.identifiedBrowserCount+'; тестовых: '+result.identity.test.identifiedBrowserCount+'.','Если владелец не отмечен, внешняя аудитория не определена; кандидат — верхняя оценка. Ни один город не исключается.','');
for(const [n,p] of Object.entries(result.periods)){
  lines.push('## '+n+' дней: '+p.date1+' — '+p.date2,'Посетители | Визиты | Просмотры | Среднее время (с) | Отказы (%)','--- | --- | --- | --- | ---',fmt(p.externalCandidate.totals), '', 'Верхняя оценка внешней аудитории (HTTP '+p.externalCandidate.status+'): '+fmt(p.externalCandidate.totals), 'Все визиты: '+fmt(p.all.totals), 'Не роботы: '+fmt(p.humans.totals),'');
  for(const k of Object.keys(groups)){
    const r=p[k];lines.push('### '+({sources:'Источники',countries:'Страны',cities:'Города',devices:'Устройства',os:'Операционные системы',newReturning:'Новые и повторные визиты',robots:'Роботы'}[k])+' (HTTP '+r.status+')','Группа | Посетители | Визиты | Просмотры | Время (с) | Отказы (%)','--- | --- | --- | --- | --- | ---');
    for(const row of r.rows||[])lines.push(row.label+' | '+fmt(row.metrics));lines.push('');
  }
}
lines.push('Управление: HTTP счетчик '+c.status+', цели '+g.status+', фильтры '+f.status+'.','Только GET; право metrika:write не проверено изменением данных. Идентификаторы посетителей и секреты не выводятся.');
if(process.env.GITHUB_STEP_SUMMARY)appendFileSync(process.env.GITHUB_STEP_SUMMARY,lines.join('\n')+'\n');
if(!Object.values(result.periods).every(x=>x.all.status===200&&x.externalCandidate.status===200))process.exitCode=1;
