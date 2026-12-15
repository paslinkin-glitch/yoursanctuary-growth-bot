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
