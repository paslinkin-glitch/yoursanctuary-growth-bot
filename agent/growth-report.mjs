import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
const dayNum=s=>{if(!/^\d{4}-\d{2}-\d{2}$/.test(s)) throw Error("Invalid date"); const n=Date.parse(s+"T00:00:00Z"); if(!Number.isFinite(n)||new Date(n).toISOString().slice(0,10)!==s)throw Error("Invalid calendar day");return n/86400000;};
export function summarize(metrics, attribution={}, scout={}, asOf) {
  const limit=dayNum(asOf);
  const rows=Object.entries(metrics?.snapshots??{}).map(([date,count])=>({date,day:dayNum(date),count})).filter(x=>x.day<=limit).sort((a,b)=>a.day-b.day);
  if(rows.some(x=>!Number.isSafeInteger(x.count)||x.count<0))throw Error("Invalid member count");
  if(!rows.length)return {asOf,latest:null,notes:["No member count snapshots"]};
  const latest=rows.at(-1),previous=rows.at(-2)??null,baseline=rows[0];
  const older=rows.filter(x=>x.day<=latest.day-7).at(-1)??null;
  const pair=(a,b)=>a&&b?{from:a.date,to:b.date,fromCount:a.count,toCount:b.count,net:b.count-a.count,intervalDays:b.day-a.day}:null;
  return {asOf,latest:{date:latest.date,count:latest.count,ageDays:limit-latest.day},sincePrevious:pair(previous,latest),sinceAtLeastSevenDays:pair(older,latest),sinceBaseline:pair(baseline,latest),attributionLinks:Array.isArray(attribution?.links)?attribution.links.length:null,attributionJoins:null,uniqueScoutRecommendations:Array.isArray(scout?.sent)?new Set(scout.sent).size:null,siteSessions:null,firstSwipe:null,d1:null,d7:null,notes:["Net member change is not gross joins or organic growth.","Attribution links and recommendations do not prove visits, partnerships or conversions.","Snapshot intervals are actual, not daily totals."]};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  const [m,a,s,asOf]=process.argv.slice(2);
  if(!m||!a||!s||!asOf)throw Error("Usage: node agent/growth-report.mjs metrics.json attribution.json scout.json YYYY-MM-DD");
  const read=p=>JSON.parse(readFileSync(p,"utf8"));
  console.log(JSON.stringify(summarize(read(m),read(a),read(s),asOf),null,2));
}
