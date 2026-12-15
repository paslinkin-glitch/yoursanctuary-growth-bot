import {collect} from "./web-traffic-private-analytics.mjs";
import test from "node:test";
import assert from "node:assert/strict";
const at="2026-12-15T22:30:00Z";
test("missing credentials never calls provider",async()=>{const r=await collect(()=>{throw Error("forbidden")},{},at);assert.equal(r.checks.yandexMetrika.reason,"missing_yandex_metrika_readonly_token");assert.equal(r.window.startDate,"2026-12-09");assert.equal(r.window.endDate,"2026-12-15");assert.deepEqual(Object.keys(r.checks),["yandexMetrika"])});
test("exact counter, domain and completed dates; no personal data",async()=>{
 const calls=[];
 const get=async(e,p)=>{calls.push([e,p]);if(e==="ymTotals")return{status:200,data:{totals:[27,39,57],sampled:false,sample_share:1,private:"SECRET_A"}};return{status:200,data:{data:[{dimensions:[{id:"social",name:"SECRET_B"}],metrics:[4,5,6]},{dimensions:[{id:"USER_PRIVATE"}],metrics:[1,2,3]}],sampled:false}}};
 const r=await collect(get,{ymConfigured:true},at);
 assert.deepEqual(r.sources.yandexMetrika.totals,{users:27,visits:39,pageviews:57});
 assert.equal(r.sources.yandexMetrika.channels[1].channel,"other/unknown");assert.equal(calls.length,2);
 assert.equal(calls[0][1].ids,"115057699");assert.equal(calls[0][1].id,undefined);assert.equal(calls[0][1].filters,"ym:s:startURLDomain=.('yoursanctuary.ru','www.yoursanctuary.ru')");assert.equal(calls[0][1].date1,"2026-12-09");assert.equal(calls[0][1].date2,"2026-12-15");
 assert.ok(!JSON.stringify(r).includes("SECRET"));assert.ok(!JSON.stringify(r).includes("USER_PRIVATE"));assert.equal(r.checks.yandexMetrika.result,"verified");
});
test("denied access and empty report are not fabricated zeros",async()=>{const a=await collect(async()=>({status:403}),{ymConfigured:true},at);assert.equal(a.checks.yandexMetrika.reason,"access_denied_or_api_disabled");assert.equal(a.sources.yandexMetrika,undefined);const b=await collect(async()=>({status:200,data:{}}),{ymConfigured:true},at);assert.equal(b.checks.yandexMetrika.result,"no_new_data");assert.equal(b.sources.yandexMetrika,undefined)});
test("genuine reported zero is preserved; failed breakdown does not erase totals",async()=>{const r=await collect(async(e)=>e==="ymTotals"?{status:200,data:{totals:[0,0,0],sampled:false}}:{status:400},{ymConfigured:true},at);assert.equal(r.sources.yandexMetrika.totals.users,0);assert.equal(r.sources.yandexMetrika.channelsStatus,"http_400");assert.equal(r.checks.yandexMetrika.result,"verified")});
test("sampled data labelled, distinct users not summed from channels",async()=>{const r=await collect(async(e)=>e==="ymTotals"?{status:200,data:{totals:[12,20,40],sampled:true,sample_share:.5}}:{status:200,data:{data:[{dimensions:[{id:"direct"}],metrics:[10,10,20]},{dimensions:[{id:"social"}],metrics:[8,10,20]}],sampled:true}},{ymConfigured:true},at);assert.equal(r.sources.yandexMetrika.totals.users,12);assert.equal(r.sources.yandexMetrika.sampled,true);assert.equal(r.sources.yandexMetrika.sampleShare,.5)});
