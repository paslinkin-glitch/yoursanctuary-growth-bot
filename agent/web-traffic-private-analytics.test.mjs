import {collect} from "./web-traffic-private-analytics.mjs";
import test from "node:test";
import assert from "node:assert/strict";
const at="2026-12-15T22:30:00Z";
test("no credentials does not touch network",async()=>{const r=await collect(()=>{throw Error("forbidden")},{},at);assert.equal(r.checks.yandexMetrika.reason,"missing_yandex_metrika_readonly_token");assert.equal(r.checks.googleAnalytics.result,"unavailable");assert.equal(r.window.startDate,"2026-12-09");assert.equal(r.window.endDate,"2026-12-15")});
test("reports aggregate counts for exact site and never includes private fields",async()=>{
 const calls=[];
 const get=async(e,p)=>{calls.push([e,p]);if(e==="gaTotals")return{status:200,data:{rows:[{metricValues:[{value:"12"},{value:"15"},{value:"30"}]}],metadata:{timeZone:"Asia/Vladivostok",private:"SECRET_A"}}};if(e==="gaChannels")return{status:200,data:{rows:[{dimensionValues:[{value:"Organic Social"}],metricValues:[{value:"2"},{value:"3"},{value:"4"}]},{dimensionValues:[{value:"USER_PRIVATE"}],metricValues:[{value:"1"},{value:"2"},{value:"3"}]}]}};if(e==="ymTotals")return{status:200,data:{totals:[11,14,20],sampled:false,sample_share:1,private:"SECRET_B"}};return{status:200,data:{data:[{dimensions:[{id:"social",name:"SECRET_C"}],metrics:[4,5,6]}]}}};
 const r=await collect(get,{gaConfigured:true,ymConfigured:true},at);
 assert.equal(r.sources.googleAnalytics.totals.totalUsers,12);assert.equal(r.sources.yandexMetrika.totals.users,11);assert.equal(r.sources.googleAnalytics.channels[1].channel,"Other/unknown");
 assert.equal(calls[0][1].dimensionFilter.orGroup.expressions[0].filter.stringFilter.value,"yoursanctuary.ru");assert.equal(calls[2][1].ids,"115057699");assert.equal(calls[2][1].id,undefined);assert.equal(calls[2][1].filters,"ym:s:startURLDomain=.(\'yoursanctuary.ru\',\'www.yoursanctuary.ru\')");
 assert.ok(!JSON.stringify(r).includes("SECRET"));assert.ok(!JSON.stringify(r).includes("USER_PRIVATE"));assert.equal(r.checks.googleAnalytics.result,"verified");
});
test("permission failure does not block the second provider; no fabricated zeros",async()=>{const r=await collect(async(e)=>e==="gaTotals"?{status:403}:{status:200,data:{totals:[0,0,0],sampled:false,data:[]}},{gaConfigured:true,ymConfigured:true},at);assert.equal(r.checks.googleAnalytics.reason,"access_denied_or_api_disabled");assert.equal(r.sources.googleAnalytics,undefined);assert.equal(r.sources.yandexMetrika.totals.users,0)});
test("empty GA report is unknown, not zero",async()=>{const r=await collect(async()=>({status:200,data:{}}),{gaConfigured:true},at);assert.equal(r.checks.googleAnalytics.result,"no_new_data");assert.equal(r.sources.googleAnalytics,undefined)});
