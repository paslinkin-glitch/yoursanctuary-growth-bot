import test from 'node:test';
import assert from 'node:assert/strict';
import {collect} from './postzen-private-analytics.mjs';
const at="2026-12-16T01:00:00.000Z", publishedAt="2026-12-15T00:00:00Z";
const accounts=[{_id:"ig",platform:"instagram",username:"p.a.slinkin",status:"connected",token:"DO_NOT_LOG"},{_id:"tg",platform:"telegram",username:"yoursanctuary_ru",status:"connected"}];
const ig={_id:"one",mediaItems:[{type:"image"}],content:"private-caption-not-for-log",platforms:[{platform:"instagram",accountId:"ig",status:"published",platformPostUrl:"https://www.instagram.com/p/abc/?secret=omit",publishedAt}]};
const tg={_id:"two",mediaItems:[],platforms:[{platform:"telegram",accountId:"tg",status:"published",platformPostUrl:"https://t.me/yoursanctuary_ru/39",publishedAt}]};
test('missing secret never calls API',async()=>{const r=await collect(()=>{throw Error("network forbidden")},at,false);assert.equal(r.checks.instagram.reason,"missing_readonly_key")});
test('exact accounts, private allowlist, null unsupported, actual published posts only',async()=>{
 const get=async(e,p)=>e==="accounts"?{code:200,data:{accounts}}:e==="posts"?{code:200,data:{posts:p.accountId==="ig"?[ig,{...ig,_id:"draft",platforms:[{...ig.platforms[0],status:"draft",platformPostUrl:"https://www.instagram.com/p/draft/"}]}]:[tg]}}:{code:200,data:{posts:[{_id:"one",platformAnalytics:[{platform:"instagram",accountId:"ig",analytics:{views:21,likes:0,reach:14,saves:2,clicks:99,comments:null,unknown:500}}]}]}};
 const r=await collect(get,at);assert.equal(r.posts.length,2);assert.equal(r.checks.instagram.result,"verified");assert.equal(r.checks.telegram.reason,"telegram_bot_api_no_post_metrics");const i=r.posts[0];assert.equal(i.publicUrl,"https://www.instagram.com/p/abc/");assert.equal(i.metrics.likes,0);assert.equal(i.metrics.clicks,null);assert.equal(i.metrics.comments,null);assert.equal(r.posts[1].metrics.views,null);assert.ok(!JSON.stringify(r).includes("DO_NOT_LOG"));assert.ok(!JSON.stringify(r).includes("private-caption"));});
test('reauth and pending: no fabricated values',async()=>{const r=await collect(async(e)=>e==="accounts"?{code:200,data:{accounts:[{...accounts[0],status:"needsReauth"},accounts[1]]}}:{code:202},at);assert.equal(r.checks.instagram.reason,"needsReauth");assert.equal(r.posts.length,0)});
test('analytics pending does not import zeros',async()=>{const r=await collect(async(e,p)=>e==="accounts"?{code:200,data:{accounts}}:e==="posts"?{code:200,data:{posts:p.accountId==="ig"?[ig]:[tg]}}:{code:202},at);assert.equal(r.checks.instagram.reason,"analytics_http_202");assert.equal(r.posts[0].metrics.views,null)});
test('no cross-account or mismatched data',async()=>{const r=await collect(async(e,p)=>e==="accounts"?{code:200,data:{accounts}}:e==="posts"?{code:200,data:{posts:p.accountId==="ig"?[ig]:[tg]}}:{code:200,data:{posts:[{_id:"one",platformAnalytics:[{platform:"instagram",accountId:"other",analytics:{views:500}}]},{_id:"unknown",analytics:{views:77}}]}},at);assert.equal(r.checks.instagram.result,"no_new_data");assert.equal(r.posts[0].metrics.views,null)});

test('external rows and missing publication timestamps in history are recovered from exact scoped published analytics',async()=>{
 const historical={...ig,platforms:[{...ig.platforms[0],publishedAt:undefined}]};
 const get=async(e,p)=>e==="accounts"?{code:200,data:{accounts}}:e==="posts"?{code:200,data:{posts:p.accountId==="ig"?[historical]:[tg]}}:{code:200,data:{posts:[
 {postzenPostId:"one",status:"published",publishedAt,mediaType:"image",platformAnalytics:[{platform:"instagram",accountId:"ig",status:"published",platformPostUrl:"https://www.instagram.com/p/abc/",syncStatus:"synced",analytics:{views:29,likes:1,lastUpdated:publishedAt}}]},
 {postId:"external",status:"published",platform:"instagram",publishedAt,mediaType:"video",platformAnalytics:[{platform:"instagram",accountId:"ig",status:"published",platformPostUrl:"https://www.instagram.com/reel/xyz/",syncStatus:"synced",analytics:{reach:14,views:20}}]},
 {postId:"wrong",status:"published",publishedAt,platformAnalytics:[{platform:"instagram",accountId:"other",status:"published",platformPostUrl:"https://www.instagram.com/p/wrong/",analytics:{views:500}}]},
 {postId:"draft",status:"draft",publishedAt,platformAnalytics:[{platform:"instagram",accountId:"ig",status:"draft",platformPostUrl:"https://www.instagram.com/p/draft/",analytics:{views:500}}]},
 {postId:"pending",status:"published",publishedAt,platformAnalytics:[{platform:"instagram",accountId:"ig",status:"published",platformPostUrl:"https://www.instagram.com/p/pending/",syncStatus:"pending",analytics:{views:0}}]}
 ]}};
 const r=await collect(get,at);
 assert.equal(r.checks.instagram.metricRows,2);
 assert.equal(r.posts.find(x=>x.id==="instagram:abc").providerUpdatedAt,"2026-12-15T00:00:00.000Z");
 assert.equal(r.posts.find(x=>x.id==="instagram:xyz").metrics.reach,14);
 assert.equal(r.posts.find(x=>x.id==="instagram:pending").metrics.views,null);
 assert.ok(!r.posts.find(x=>x.id==="instagram:wrong"||x.id==="instagram:draft"));
});
