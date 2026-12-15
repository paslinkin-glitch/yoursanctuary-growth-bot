import test from "node:test";
import assert from "node:assert/strict";
import {collect} from "./instagram-direct-analytics.mjs";
const at="2026-12-16T00:00:00Z",timestamp="2026-12-15T00:00:00+0000";
const account={user_id:"1234567",username:"p.a.slinkin",secret:"HIDDEN"};
const img={id:"1",media_type:"IMAGE",media_product_type:"FEED",permalink:"https://www.instagram.com/p/abc/?private=remove",timestamp,caption:"HIDDEN"};
const reel={id:"2",media_type:"VIDEO",media_product_type:"REELS",permalink:"https://www.instagram.com/reel/xyz/",timestamp};
const m=(name,value,period="lifetime")=>({name,period,values:[{value}]});
test("missing secret never calls API",async()=>{const r=await collect(()=>{throw Error("forbidden")},at,false);assert.equal(r.checks.instagram.reason,"missing_instagram_insights_token")});
test("wrong account stops before media",async()=>{let calls=0;const r=await collect(async()=>{calls++;return{status:200,data:{...account,username:"other"}}},at);assert.equal(calls,1);assert.equal(r.checks.instagram.reason,"account_identity_mismatch")});
test("exact account, published feed/reels, null missing, zero preserved, no raw data",async()=>{
 const get=async(path,p)=>path==="me"?{status:200,data:account}:path==="1234567/media"?{status:200,data:{data:[img,reel,{...img,id:"3",media_product_type:"STORY"},{...img,id:"4",permalink:"https://evil.com/p/a/"},{...img,id:"5",timestamp:"2028-12-15T00:00:00Z"}]}}:p.metric.startsWith("ig_reels")?{status:200,data:{data:[m("ig_reels_avg_watch_time",1200),m("reels_skip_rate",32.4)]}}:{status:200,data:{data:[m("views",40),m("reach",20),m("likes",0),m("saved",2),m("comments",7,"day"),m("unknown",500)]}};
 const r=await collect(get,at);assert.equal(r.checks.instagram.result,"verified");assert.equal(r.posts.length,2);assert.equal(r.posts[0].metrics.likes,0);assert.equal(r.posts[0].metrics.comments,null);assert.equal(r.posts[0].metrics.saves,2);assert.equal(r.posts[0].metrics.impressions,null);assert.equal(r.posts[1].reelInsights.reels_skip_rate,32.4);assert.ok(!JSON.stringify(r).includes("HIDDEN"));assert.ok(!JSON.stringify(r).includes("private="));
});
test("expired token and permission rejection are fail closed",async()=>{
 const r=await collect(async()=>({status:400,apiCode:190}),at);assert.equal(r.checks.instagram.reason,"token_invalid_or_expired");
 const p=await collect(async(path)=>path==="me"?{status:200,data:account}:path.endsWith("/media")?{status:200,data:{data:[img,reel]}}:{status:400,apiCode:200},at);assert.equal(p.checks.instagram.result,"unavailable");assert.equal(p.checks.instagram.reason,"insights_permission_or_access_denied");assert.equal(p.posts[0].metrics.views,null);
});
test("empty result is not zero",async()=>{const r=await collect(async(path)=>path==="me"?{status:200,data:account}:path.endsWith("/media")?{status:200,data:{data:[img]}}:{status:200,data:{data:[]}},at);assert.equal(r.checks.instagram.result,"no_new_data");assert.equal(r.posts[0].metrics.views,null)});
test("pagination uses cursor only, ignores arbitrary next URL and duplicates",async()=>{const r=await collect(async(path,p)=>path==="me"?{status:200,data:account}:path.endsWith("/media")?p.after?{status:200,data:{data:[img,reel]}}:{status:200,data:{data:[img],paging:{next:"https://evil.com/?token=HIDDEN",cursors:{after:"next"}}}}:{status:200,data:{data:[m("views",1)]}},at);assert.equal(r.posts.length,2);assert.ok(!JSON.stringify(r).includes("HIDDEN"))});
