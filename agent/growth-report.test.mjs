import { test } from "node:test";
import assert from "node:assert/strict";
import { summarize } from "./growth-report.mjs";
test("uses actual snapshot intervals and refuses unsupported attribution",()=>{
 const x=summarize({snapshots:{"2026-12-03":3,"2026-12-05":307,"2026-12-07":303,"2026-12-15":304}},{links:[{}]},{sent:["a","a","b"]},"2026-12-16");
 assert.equal(x.latest.count,304);assert.equal(x.latest.ageDays,1);assert.equal(x.sinceAtLeastSevenDays.intervalDays,8);assert.equal(x.sinceAtLeastSevenDays.net,1);assert.equal(x.sinceBaseline.net,301);assert.equal(x.attributionJoins,null);assert.equal(x.uniqueScoutRecommendations,2);assert.equal(x.firstSwipe,null);
});
test("missing, future, invalid data",()=>{
 assert.equal(summarize({snapshots:{}},{},{}, "2026-12-16").latest,null);
 assert.equal(summarize({snapshots:{"2026-12-17":12}},{},{}, "2026-12-16").latest,null);
 assert.throws(()=>summarize({snapshots:{"2026-12-15":-1}},{},{}, "2026-12-16"));
});
