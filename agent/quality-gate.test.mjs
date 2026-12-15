import test from "node:test";
import assert from "node:assert/strict";
import { assess, REQUIRED_CHECKS } from "./quality-gate.mjs";
const stage=(id,kind)=>({id,kind});
const pass=(id,kind)=>({id,attempts:0,checks:Object.fromEntries(REQUIRED_CHECKS[kind].map(key=>[key,{status:"pass",evidence:"verified fixture: "+key}]))});
test("all required checks accepted; delivery and public publication remain unassessed",()=>{
 const requested=[stage("t","text"),stage("p","publishing_draft")];
 const x=assess({requested,results:[pass("t","text"),pass("p","publishing_draft")]});
 assert.equal(x.status,"ready"); assert.equal(x.accepted,2);assert.equal(x.delivery,"not_assessed");assert.equal(x.public_publication,"not_assessed");
});
test("missing media evidence blocks image; text remains accepted",()=>{
 const x=assess({requested:[stage("t","text"),stage("i","image")],results:[pass("t","text"),{id:"i",attempts:0,checks:{}}]});
 assert.equal(x.status,"partial");assert.equal(x.stages[1].state,"blocked");
});
test("repairable defect is returned for revision; second attempt can block",()=>{
 const r=pass("i","image");r.checks.brand_and_readability={status:"fail",evidence:"small type",repairable:true};
 assert.equal(assess({requested:[stage("i","image")],results:[r]}).status,"revise");
 r.attempts=2;assert.equal(assess({requested:[stage("i","image")],results:[r]}).status,"blocked");
});
test("missing stage cannot be ignored",()=>{
 assert.equal(assess({requested:[stage("v","video_review")],results:[]}).status,"blocked");
});
test("video brief is not accepted as a video review",()=>{
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[pass("v","video_brief")]}),/unexpected check/);
});
test("historical/unconfirmed publication connectivity blocks",()=>{
 const r=pass("p","publication_connectivity");r.checks.current_verified_status={status:"unknown",evidence:"only historical check available"};
 assert.equal(assess({requested:[stage("p","publication_connectivity")],results:[r]}).status,"blocked");
});
test("no false acceptance through empty evidence or duplicate result",()=>{
 const r=pass("t","text");r.checks.facts_and_originality.evidence=" ";
 assert.throws(()=>assess({requested:[stage("t","text")],results:[r]}),/evidence/);
 const x=pass("t","text");assert.throws(()=>assess({requested:[stage("t","text")],results:[x,x]}),/duplicate/);
});

test("image typography needs independently verified mobile evidence",()=>{
 const r=pass("i","image");delete r.checks.typography_mobile;
 const x=assess({requested:[stage("i","image")],results:[r]});
 assert.equal(x.status,"blocked");assert.equal(x.stages[0].issues[0].check,"typography_mobile");
});
test("video editing and color cannot be inferred from successful export",()=>{
 const r=pass("v","video_review");
 delete r.checks.dramaturgy_and_editing;delete r.checks.color_and_realism;delete r.checks.typography_mobile;
 const x=assess({requested:[stage("v","video_review")],results:[r]});
 assert.equal(x.status,"blocked");assert.deepEqual(x.stages[0].issues.map(i=>i.check),["dramaturgy_and_editing","color_and_realism","typography_mobile"]);
});
test("failed title design calls for revision and blocks after two attempts",()=>{
 const r=pass("v","video_review");r.checks.typography_mobile={status:"fail",evidence:"Title reads like automatic subtitles and loses contrast at a cut",repairable:true};
 assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"revise");
 r.attempts=2;assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"blocked");
});

test("reference calibration cannot be replaced by a generic quality pass",()=>{
 for (const kind of ["image","video_brief","video_review"]) {
  const r=pass("v",kind);delete r.checks.reference_calibration;
  const q=assess({requested:[stage("v",kind)],results:[r]});
  assert.equal(q.status,"blocked");assert.equal(q.stages[0].issues[0].check,"reference_calibration");
 }
});
