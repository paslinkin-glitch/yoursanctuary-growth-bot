import test from "node:test";
import assert from "node:assert/strict";
import { summarize } from "./post-analytics.mjs";
const now="2026-12-16T12:00:00Z";
const source={kind:"fixture",url:"https://example.invalid/source"};
const post=(id,platform="instagram",format="photo",obs=[])=>({id,platform,format,publicUrl:"https://example.invalid/"+id,publishedAt:"2026-12-15T12:00:00Z",publicationSource:source,observations:obs});
const observation=(metrics,observedAt=now)=>({observedAt,metrics,source});
const reg=(posts=[],aggregateObservations=[])=>({schemaVersion:1,posts,aggregateObservations});
test("historical aggregate never becomes individual post metrics",()=>{const x=summarize(reg([],[{platform:"instagram",observedAt:"2026-12-11T09:21:28Z",source,postCount:7,metrics:{views:213,likes:7}}]),now);assert.equal(x.trackedPosts,0);assert.equal(x.aggregates[0].metrics.views,213);assert.equal(x.aggregates[0].metrics.clicks,null);assert.equal(x.aggregates[0].ageDays,5)});
test("missing observations and missing metrics remain unknown",()=>{const x=summarize(reg([post("a"),post("b","instagram","photo",[observation({views:20,likes:1})])]),now);assert.equal(x.posts[0].latest,null);assert.equal(x.posts[1].latest.metrics.saves,null);assert.equal(x.posts[1].latest.interactions,null);assert.equal(x.posts[1].latest.engagementRate,null)});
test("uses explicit denominator and complete engagement metrics",()=>{const x=summarize(reg([post("a","instagram","photo",[observation({reach:20,views:30,likes:1,comments:1,shares:0,saves:2})])]),now);assert.equal(x.posts[0].latest.engagementRate,20);assert.equal(x.posts[0].latest.denominator,"reach");assert.equal(x.posts[0].latest.metrics.clicks,null)});
test("groups only same platform, format and age; no cross-channel comparisons",()=>{const obs=[observation({views:100})];const x=summarize(reg([post("a","instagram","photo",obs),post("b","instagram","photo",obs),post("c","telegram","photo",obs),post("d","instagram","reel",obs)]),now);assert.equal(x.comparableGroups.length,1);assert.equal(x.comparableGroups[0].sampleSize,2)});
test("rejects duplicate post IDs, future observations and negative counts",()=>{assert.throws(()=>summarize(reg([post("a"),post("a")]),now),/duplicate/);assert.throws(()=>summarize(reg([post("a","instagram","photo",[observation({views:1},"2026-12-17T12:00:00Z")])]),now),/future/);assert.throws(()=>summarize(reg([post("a","instagram","photo",[observation({views:-1})])]),now),/invalid metric/)});

test("separate Reel observations retain provider units and compare only known 3-second skip at equal age",()=>{
 const a={...post("a","instagram","reel",[observation({views:10,firstSwipes:null})]),reelObservations:[observation({skipRate:25.3,avgWatchTimeMs:1200,totalWatchTimeMs:8000})]};
 const b={...post("b","instagram","reel"),reelObservations:[observation({skipRate:0,avgWatchTimeMs:0})]};
 const c={...post("c","instagram","reel"),reelObservations:[observation({skipRate:null,avgWatchTimeMs:1000})]};
 const d={...post("d","instagram","reel"),publishedAt:"2026-12-13T12:00:00Z",reelObservations:[observation({skipRate:50})]};
 const x=summarize(reg([a,b,c,d]),now);
 assert.equal(x.reelsWithMetrics,4);assert.equal(x.reelComparableGroups.length,1);assert.equal(x.reelComparableGroups[0].sampleSize,2);
 assert.equal(x.posts[0].latest.metrics.firstSwipes,null);assert.equal(x.posts[0].latestReel.metrics.avgWatchTimeMs,1200);assert.equal(x.posts[1].latestReel.metrics.skipRate,0);
 assert.equal(x.reelComparableGroups[0].posts[0].avgWatchTimeMs,undefined);
});
test("rejects invalid, duplicate or non-Reels extended observations",()=>{
 const p=post("a","instagram","reel");const o=observation({skipRate:101});
 assert.throws(()=>summarize(reg([{...p,reelObservations:[o]}]),now),/invalid reel metric/);
 assert.throws(()=>summarize(reg([{...p,format:"image",reelObservations:[observation({skipRate:20})]}]),now),/only for Instagram reels/);
 const valid=observation({skipRate:20});assert.throws(()=>summarize(reg([{...p,reelObservations:[valid,valid]}]),now),/duplicate/);
});
