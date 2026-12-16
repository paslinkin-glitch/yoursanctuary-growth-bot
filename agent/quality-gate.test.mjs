import test from "node:test";
import assert from "node:assert/strict";
import { assess, REQUIRED_CHECKS, OWNER_BENCHMARK_ACCOUNT, OWNER_REJECTED_SHA256, validateImageSearch } from "./quality-gate.mjs";
const stage=(id,kind)=>({id,kind});
const fixtureHash="a".repeat(64);
const fixtureFields = (key, kind) => ({
 image_source_search:{route:"licensed_photo",completed_before_production:true,searches:[{provider:"A",search_url:"https://a.example/search",query:"winter",completed:true,observation:"fixture candidate checked",candidates:[{url:"https://a.example/photo",disposition:"eligible",reason:"usable fixture",inspected:true,downloaded_sha256:fixtureHash,license_url:"https://a.example/license",author:"fixture author",commercial_and_adaptation_allowed:true}]},{provider:"B",search_url:"https://b.example/search",query:"winter",completed:true,observation:"fixture no relevant results",candidates:[]}],selected_url:"https://a.example/photo",source_sha256:fixtureHash},
 anatomy_and_interaction:{reviewed_sha256:fixtureHash,full_and_detail_inspected:true,people_visible:true,hands_visible:true,fingers_visible:true,object_contact_visible:true,critical_defects:0,body:"pass",hands:"pass",fingers:"pass",object_contact:"pass",observation:"fixture inspected body, grip and fingers"},
 production_preflight:{purpose:"ad",candidate_refs:["source-a","source-b"],selected_source_ref:"source-a",feasible_plan:"verified fixture plan",completed_before_export:true,new_interface_capture:false,interface_mode:"owner_provided_existing",owner_existing_source_authorized:true,product_source_ref:"actual-app",product_source_sha256:fixtureHash,composition_mode:kind==="image"?"integrated_scene":"motivated_screen_cut"},
 owner_benchmark:{reference_account:OWNER_BENCHMARK_ACCOUNT,reference_url:"https://www.instagram.com/reel/fixture/",reference_observed_on:"2026-12-16",reference_inspected:true,reference_measurement_basis:"visible_capture",reference_metrics:{dimensions:[720,1280],luma_p10_p50_p90:[20,100,200],title_bbox_pct:[25,40,50,8]},export_metrics:{dimensions:[1080,1920],luma_p10_p50_p90:[28,110,201],title_bbox_pct:[25,42,48,8]},adaptation_reason:"fixture original composition",reference_timed_observations:[{seconds:0,observation:"opening"},{seconds:3,observation:"cut"}],reference_media_kind:"video",motion_observation:"fixture cuts and timing",reviewed_sha256:fixtureHash,mobile_comparison:true,composition_observation:"fixture composition",typography_observation:"fixture typography",originality_observation:"fixture originality"},
 temporal_review:{reviewed_sha256:fixtureHash,decoded_all_frames:true,duration_seconds:10,covered_from:0,covered_to:10,method:"ordered_frame_review",max_sample_gap_seconds:0.5,critical_windows:"fixture 2–3s",critical_frames_inspected:true}
}[key]??{});
const pass=(id,kind)=>({id,attempts:0,artifact_sha256:fixtureHash,checks:Object.fromEntries(REQUIRED_CHECKS[kind].map(key=>[key,key==="independent_art_review"?{status:"pass",evidence:"verified fixture: "+key,reviewer_kind:"separate_agent",reviewer_ref:"fixture-review",reviewed_sha256:fixtureHash}:{status:"pass",evidence:"verified fixture: "+key,...fixtureFields(key,kind)}]))});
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

test("old visually weak exports cannot pass without independent art acceptance",()=>{
 for (const kind of ["image","video_review"]) {
  const r=pass("v",kind);delete r.checks.independent_art_review;
  assert.equal(assess({requested:[stage("v",kind)],results:[r]}).status,"blocked");
  r.checks.independent_art_review={status:"unknown",evidence:"Only producer self-review available"};
  assert.equal(assess({requested:[stage("v",kind)],results:[r]}).status,"blocked");
 }
});
test("independent art review is tied to the exact new file; self-review is invalid",()=>{
 const r=pass("v","video_review"),report={requested:[stage("v","video_review")],results:[r]};
 r.checks.independent_art_review.reviewed_sha256="b".repeat(64);
 assert.throws(()=>assess(report),/exact artifact/);
 r.checks.independent_art_review.reviewed_sha256=fixtureHash;
 r.checks.independent_art_review.reviewer_kind="self";
 assert.throws(()=>assess(report),/separate reviewer/);
 r.checks.independent_art_review.reviewer_kind="human";
 assert.equal(assess(report).status,"ready");
});
test("screen seams and inconsistent screen-to-app cuts block otherwise valid exports",()=>{
 for (const [kind,key,detail] of [["image","art_direction_and_compositing","white strips along curved screen edge"],["video_review","screen_continuity_and_compositing","phone shows forest; next shot unrelated misty meadow"]]) {
  const r=pass("v",kind);r.checks[key]={status:"fail",evidence:detail,repairable:true};
  const report={requested:[stage("v",kind)],results:[r]};
  assert.equal(assess(report).status,"revise");
  r.attempts=2;assert.equal(assess(report).status,"blocked");
 }
});
test("reviewer rejection cannot be offset by other passing criteria",()=>{
 const r=pass("v","image");
 r.checks.independent_art_review={status:"fail",evidence:"Visible pasted display and poor composition",repairable:true};
 assert.equal(assess({requested:[stage("v","image")],results:[r]}).status,"revise");
 r.attempts=2;assert.equal(assess({requested:[stage("v","image")],results:[r]}).status,"blocked");
});

test("ad with a floating screen cannot receive preflight pass",()=>{
 const r=pass("i","image"); r.checks.production_preflight.composition_mode="split_collage";
 assert.throws(()=>assess({requested:[stage("i","image")],results:[r]}),/floating display/);
});
test("no preflight approval without authentic product material and source selection",()=>{
 const r=pass("v","video_review");delete r.checks.production_preflight.product_source_sha256;
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/authentic product/);
 r.checks.production_preflight.product_source_sha256=fixtureHash;r.checks.production_preflight.candidate_refs=["same","same"];
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/two distinct/);
});
test("benchmark cannot be replaced by an unsupported self-rating",()=>{
 const r=pass("i","image");r.checks.owner_benchmark.reference_account="yoursanctuary";
 assert.throws(()=>assess({requested:[stage("i","image")],results:[r]}),/actual file comparison/);
});
test("owner rejected exact file stays blocked even with passing independent review",()=>{
 const r=pass("i","image");r.artifact_sha256=OWNER_REJECTED_SHA256[0];
 r.checks.independent_art_review.reviewed_sha256=r.artifact_sha256;r.checks.owner_benchmark.reviewed_sha256=r.artifact_sha256;r.checks.anatomy_and_interaction.reviewed_sha256=r.artifact_sha256;
 const q=assess({requested:[stage("i","image")],results:[r]});
 assert.equal(q.status,"blocked");assert.equal(q.stages[0].issues[0].check,"owner_decision");
});
test("video stills do not prove full temporal review",()=>{
 const r=pass("v","video_review");r.checks.temporal_review.max_sample_gap_seconds=2;
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/dense temporal sampling/);
 r.checks.temporal_review.max_sample_gap_seconds=0.5;r.checks.temporal_review.covered_to=5;
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/end-to-end coverage/);
});

test("profile URL alone and unrelated content do not establish an inspected reference",()=>{
 const r=pass("i","image"); r.checks.owner_benchmark.reference_url="https://www.instagram.com/goodmorning_helen/";
 assert.throws(()=>assess({requested:[stage("i","image")],results:[r]}),/@goodmorning_helen/);
});
test("video benchmark requires observed motion, not only a still image",()=>{
 const r=pass("v","video_review");r.checks.owner_benchmark.reference_media_kind="photo";
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/@goodmorning_helen/);
});

test("reference adjectives or ratings cannot replace measured geometry and brightness",()=>{
 const r=pass("i","image");delete r.checks.owner_benchmark.reference_metrics;
 assert.throws(()=>assess({requested:[stage("i","image")],results:[r]}),/measured reference\/export/);
});
test("timestamped observations of the real video reference are required",()=>{
 const r=pass("v","video_review");r.checks.owner_benchmark.reference_timed_observations=[{seconds:0,observation:"cover"}];
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/timestamped moments/);
});

test("owner's temporary freeze allows branded ads without visible app screen",()=>{
 const r=pass("v","video_review"), c=r.checks.production_preflight;
 c.interface_mode="not_shown"; c.composition_mode="brand_story_no_screen";c.brand_connection="original cinematic journey with accurate product promise";
 delete c.product_source_ref; delete c.product_source_sha256; delete c.owner_existing_source_authorized;
 assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"ready");
 delete c.brand_connection;assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/product-relevant story/);
});
test("new recording cannot pass while the owner's temporary freeze is active",()=>{
 const r=pass("v","video_review");r.checks.production_preflight.new_interface_capture=true;
 assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}),/prohibits any new interface capture/);
});
test("old authentic footage only if explicitly owner-authorized",()=>{
 const r=pass("i","image");r.checks.production_preflight.owner_existing_source_authorized=false;
 assert.throws(()=>assess({requested:[stage("i","image")],results:[r]}),/explicit owner authorization/);
});

test("generation without two distinct completed searches is rejected",()=>{
 const c=pass("i","image").checks.image_source_search;c.route="imagegen";c.fallback_authorized=true;c.fallback_reason="fixture unsuitable";c.searches.pop();
 assert.throws(()=>validateImageSearch(c,true),/two completed/);
});
test("a suitable licensed photo forbids generation",()=>{
 const c=pass("i","image").checks.image_source_search;c.route="imagegen";c.fallback_authorized=true;c.fallback_reason="fixture unsuitable";
 assert.throws(()=>validateImageSearch(c,true),/suitable licensed photograph/);
 c.searches[0].candidates[0].disposition="rejected";c.searches[0].candidates[0].reason="subject unsuitable";
 assert.equal(validateImageSearch(c,true),true);
});
test("image cannot pass with missing source receipt or anatomy inspection",()=>{
 const r=pass("i","image"),q={requested:[stage("i","image")],results:[r]};
 delete r.checks.image_source_search;assert.equal(assess(q).status,"blocked");
 r.checks.image_source_search=pass("i","image").checks.image_source_search;
 delete r.checks.anatomy_and_interaction;assert.equal(assess(q).status,"blocked");
});
test("duplicated hands or uninspected anatomy cannot be marked accepted",()=>{
 const r=pass("i","image"),q={requested:[stage("i","image")],results:[r]},a=r.checks.anatomy_and_interaction;
 a.critical_defects=1;assert.throws(()=>assess(q),/zero critical defects/);
 a.critical_defects=0;a.hands="not_visible";assert.throws(()=>assess(q),/Visible anatomy/);
 a.hands="pass";a.reviewed_sha256="b".repeat(64);assert.throws(()=>assess(q),/exact final/);
});
test("a photo without people can pass when absence is explicitly inspected",()=>{
 const r=pass("i","image"),a=r.checks.anatomy_and_interaction;
 Object.assign(a,{people_visible:false,hands_visible:false,fingers_visible:false,object_contact_visible:false,body:"not_visible",hands:"not_visible",fingers:"not_visible",object_contact:"not_visible",observation:"No people, hands or human contact in frame"});
 assert.equal(assess({requested:[stage("i","image")],results:[r]}).status,"ready");
});

test("Telegram delivery gate rejects media without exact accepted receipt", async()=>{
 const {validateDelivery}=await import("./delivery-gate.mjs");
 const url="https://chatgpt.com/library?file_id=libfile_fixture&account_id=personal",body="MEDIA_IMAGE: "+url;
 const r=pass("i","image"),report={requested:[stage("i","image")],results:[r]};
 assert.throws(()=>validateDelivery(body,null),/receipt/);
 assert.throws(()=>validateDelivery(body,report),/exact final/);
 r.delivery_url=url;assert.equal(validateDelivery(body,report),true);
 r.checks.anatomy_and_interaction={status:"fail",evidence:"duplicate hand",repairable:true};
 assert.throws(()=>validateDelivery(body,report),/exact final/);
 assert.equal(validateDelivery("ordinary text",null),true);
});
