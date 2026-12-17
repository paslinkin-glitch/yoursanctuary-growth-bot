import test from "node:test";
import assert from "node:assert/strict";
import { DESIGN_HASH, assess, REQUIRED_CHECKS, OWNER_BENCHMARK_ACCOUNT, OWNER_REJECTED_SHA256, ART_CRITERIA, validateImageSearch } from "./quality-gate.mjs";
import { obsoletePublicBrand } from "./delivery-gate.mjs";
test("Official website is allowed in advertising caption; obsolete public brand is not",()=>{
 assert.equal(obsoletePublicBrand("Откройте https://yoursanctuary.ru/."),false);
 assert.equal(obsoletePublicBrand("Откройте yoursanctuary.ru"),false);
 assert.equal(obsoletePublicBrand("YOURSANCTUARY"),true);
 assert.equal(obsoletePublicBrand("https://yoursanctuary.ru.fake/"),true);
 assert.equal(obsoletePublicBrand("Смени мир свайпом"),true);
});
const stage=(id,kind)=>({id,kind});
const fixtureHash="a".repeat(64);
const planHash="c".repeat(64);
test("Openverse must bind CC0 search to its actual upstream bank",()=>{
 const record=(provider,host)=>({provider,search_url:"https://api.openverse.org/v1/images/?q=winter&source="+provider+"&license=cc0",query:"winter",completed:true,observation:"official provider search",candidates:[{url:"https://"+host+"/photo/fixture",disposition:"rejected",reason:"rejected fixture"}]});
 const c={status:"pass",evidence:"two real searches",route:"imagegen",completed_before_production:true,fallback_authorized:true,fallback_reason:"No suitable photos",searches:[record("stocksnap","stocksnap.io"),record("wordpress","wordpress.org")]};
 assert.equal(validateImageSearch(c,true),true);
 c.searches[1].candidates[0].url="https://other.example/photo/fixture";
 assert.throws(()=>validateImageSearch(c,true));
 c.searches[1]=record("wordpress","wordpress.org");
 c.searches[1].search_url=c.searches[1].search_url.replace("source=wordpress","source=stocksnap");
 assert.throws(()=>validateImageSearch(c,true));
});
test("Unsplash search must bind the official API query to Unsplash item pages",()=>{
 const c={status:"pass",evidence:"two real searches",route:"imagegen",completed_before_production:true,fallback_authorized:true,fallback_reason:"No suitable photos",searches:[
  {provider:"unsplash",search_url:"https://api.unsplash.com/search/photos?query=winter&per_page=12",query:"winter",completed:true,observation:"official API search",candidates:[{url:"https://unsplash.com/photos/abc",disposition:"rejected",reason:"fixture"}]},
  {provider:"pexels",search_url:"https://www.pexels.com/search/winter/",query:"winter",completed:true,observation:"official search",candidates:[]}
 ]};
 assert.equal(validateImageSearch(c,true),true);
 c.searches[0].search_url="https://api.unsplash.com/search/photos?query=summer&per_page=12";
 assert.throws(()=>validateImageSearch(c,true));
});
const fixtureFields = (key, kind) => ({
 final_execution_review:{reviewed_sha256:fixtureHash,plan_compliance:true,plan_preview_sha256:planHash,plan_deviation:"",critical_defects:0,issues:[],artifact_inspected:true,reviewer_kind:"separate_agent",reviewer_ref:"fixture-execution",execution_observation:"fixture execution follows approved plan"},
 typography_mobile:{text_visible:true,policy:"photo_title_v1",required:true,owner_no_text:false,reviewed_sha256:fixtureHash,authored_title:"Свет",observed_title:"Свет",mobile_readable:true,type_layout:"center",text_contrast_p10:[5]},
 catalog_uniqueness:{catalog_id:"fixture-catalog",catalog_checked_before_production:true,cross_format_compared:true,no_duplicate_story_or_scene:true,same_artistic_language:true,comparison_observation:"fixture different narrative"},
 video_source_policy:{reviewed_sha256:fixtureHash,source_clips:[{sha256:"b".repeat(64),source_url:"https://a.example/second",license_url:"https://a.example/license",author:"fixture",real_camera:true,commercial_and_adaptation_allowed:true,inspected:true},{sha256:fixtureHash,source_url:"https://a.example/video",license_url:"https://a.example/license",author:"fixture",real_camera:true,commercial_and_adaptation_allowed:true,inspected:true}],ai_generated:false,animated_photo:false,no_added_music:true,no_added_audio:true,audio_checked:true,audio_mode:"silent",audio_streams:0},
 brand_and_readability:{reviewed_sha256:fixtureHash,forbidden_slogan_absent:true,legacy_logo_absent:true,public_name_visible:true,public_name:"Твое пространство",observation:"fixture exact name and legibility"},
 image_source_search:{route:"licensed_photo",completed_before_production:true,searches:[{provider:"A",search_url:"https://a.example/search",query:"winter",completed:true,observation:"fixture candidate checked",candidates:[{url:"https://a.example/photo",disposition:"eligible",reason:"usable fixture",inspected:true,downloaded_sha256:fixtureHash,license_url:"https://a.example/license",author:"fixture author",commercial_and_adaptation_allowed:true}]},{provider:"B",search_url:"https://b.example/search",query:"winter",completed:true,observation:"fixture no relevant results",candidates:[]}],selected_url:"https://a.example/photo",source_sha256:fixtureHash},
 anatomy_and_interaction:{reviewed_sha256:fixtureHash,full_and_detail_inspected:true,people_visible:true,hands_visible:true,fingers_visible:true,object_contact_visible:true,critical_defects:0,body:"pass",hands:"pass",fingers:"pass",object_contact:"pass",observation:"fixture inspected body, grip and fingers"},
 production_preflight:{purpose:"ad",candidate_refs:["source-a","source-b"],selected_source_ref:"source-a",feasible_plan:"verified fixture plan",completed_before_export:true,new_interface_capture:false,interface_mode:"owner_provided_existing",owner_existing_source_authorized:true,product_source_ref:"actual-app",product_source_sha256:fixtureHash,composition_mode:kind==="image"?"integrated_scene":"motivated_screen_cut",plan_preview:{plan_sha256:planHash}},
 owner_benchmark:{reference_account:OWNER_BENCHMARK_ACCOUNT,reference_url:"https://www.instagram.com/reel/fixture/",reference_observed_on:"2026-12-16",reference_inspected:true,reference_measurement_basis:"visible_capture",reference_metrics:{dimensions:[720,1280],luma_p10_p50_p90:[20,100,200],title_bbox_pct:[25,40,50,8]},export_metrics:{dimensions:[1080,1920],luma_p10_p50_p90:[28,110,201],title_bbox_pct:[25,42,48,8]},adaptation_reason:"fixture original composition",reference_timed_observations:[{seconds:0,observation:"opening"},{seconds:3,observation:"cut"}],reference_media_kind:"video",motion_observation:"fixture cuts and timing",reviewed_sha256:fixtureHash,mobile_comparison:true,composition_observation:"fixture composition",typography_observation:"fixture typography",originality_observation:"fixture originality"},
 temporal_review:{reviewed_sha256:fixtureHash,decoded_all_frames:true,duration_seconds:10,covered_from:0,covered_to:10,method:"ordered_frame_review",max_sample_gap_seconds:0.5,critical_windows:"fixture 2–3s",critical_frames_inspected:true}
}[key]??{});
const pass=(id,kind)=>({id,attempts:0,artifact_sha256:fixtureHash,catalog_id:"fixture-catalog",checks:Object.fromEntries(REQUIRED_CHECKS[kind].map(key=>[key,key==="independent_art_review"?{status:"pass",evidence:"verified fixture: "+key,reviewer_kind:"separate_agent",reviewer_ref:"fixture-review",decision_stage:"plan",plan_preview_sha256:planHash,design_verdict:"pass",passed:true,issues:[],design:{version:"3.0",standard_sha256:DESIGN_HASH,artifact_sha256:fixtureHash,kind,purpose:"ad",layout:"center",contrast:[5],shots:2,cuts:[4]},reviewed_sha256:fixtureHash,artifact_inspected:true,critical_defects:0,text_visible:true,artistic_scores:Object.fromEntries(ART_CRITERIA[kind].map(k=>[k,9])),individual_observations:{...Object.fromEntries(ART_CRITERIA[kind].map(k=>[k,"fixture observation: "+k])),style:"fixture style"}}:{status:"pass",evidence:"verified fixture: "+key,...fixtureFields(key,kind)}]))});
test("all required checks accepted; delivery and public publication remain unassessed",()=>{
 const requested=[stage("t","text"),stage("p","publishing_draft")];
 const draft=pass("p","publishing_draft");delete draft.artifact_sha256;draft.checks.exact_media_and_rights.text_only=true;
 const x=assess({requested,results:[pass("t","text"),draft]});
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
test("video title design permits one repair and requires a passing review",()=>{
 const r=pass("v","video_review");r.checks.typography_mobile={status:"fail",evidence:"Title reads like automatic subtitles and loses contrast at a cut",repairable:true};
 assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"revise");
 r.attempts=1;assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"revise");
 r.attempts=2;assert.equal(assess({requested:[stage("v","video_review")],results:[r]}).status,"blocked");
 r.attempts=3;assert.throws(()=>assess({requested:[stage("v","video_review")],results:[r]}));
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
test("video art is decided on the plan; final execution is a separate non-art gate",()=>{
 const q=artReport("video_review"),r=q.results[0];
 delete r.checks.final_execution_review;
 let verdict=assess(q);
 assert.equal(verdict.status,"blocked");
 assert.ok(verdict.stages[0].issues.some(i=>i.check==="final_execution_review"));

 const extra=artReport("video_review");
 extra.results[0].checks.final_execution_review.artistic_scores={meaning:9};
 assert.throws(()=>assess(extra),/second subjective art review/);

 const wrongPlan=artReport("video_review");
 wrongPlan.results[0].checks.final_execution_review.plan_preview_sha256="d".repeat(64);
 assert.throws(()=>assess(wrongPlan),/same plan proof/);

 const wrongStage=artReport("video_review");
 wrongStage.results[0].checks.independent_art_review.decision_stage="final";
 assert.throws(()=>assess(wrongStage),/plan proof before assembly/);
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
 const r=pass("i","image");r.artifact_sha256=OWNER_REJECTED_SHA256[0];r.checks.independent_art_review.design.artifact_sha256=r.artifact_sha256;r.checks.typography_mobile.reviewed_sha256=r.artifact_sha256;
 r.checks.independent_art_review.reviewed_sha256=r.artifact_sha256;r.checks.owner_benchmark.reviewed_sha256=r.artifact_sha256;r.checks.anatomy_and_interaction.reviewed_sha256=r.artifact_sha256;r.checks.brand_and_readability.reviewed_sha256=r.artifact_sha256;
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
 const {validateDelivery,bodyHash}=await import("./delivery-gate.mjs");
 const url="https://chatgpt.com/library?file_id=libfile_fixture&account_id=personal",body="MEDIA_IMAGE: "+url;
 const r=pass("i","image"),report={requested:[stage("i","image")],results:[r],body_sha256:bodyHash(body)};
 assert.throws(()=>validateDelivery(body,null),/receipt/);
 const catalog={version:1,legacy_uninspected:[],entries:[{id:"fixture-catalog",task_ref:"1",kind:"image",purpose:"ad",status:"accepted",artifact_sha256:fixtureHash,delivery_url:url,title:"Fixture",story_key:"fixture story",scene_key:"fixture scene",description:"fixture",source_sha256s:[fixtureHash],source_refs:["https://a.example/photo"]}]};
 assert.throws(()=>validateDelivery(body,report,catalog,"1"),/exact final/);
 r.delivery_url=url;assert.equal(validateDelivery(body,report,catalog,"1"),true);
 r.checks.anatomy_and_interaction={status:"fail",evidence:"duplicate hand",repairable:true};
 assert.throws(()=>validateDelivery(body,report,catalog,"1"),/exact final/);
 assert.equal(validateDelivery("ordinary text",null),true);
});

test("forbids generated video and added music",()=>{
 const r=pass("v","video_review"),q={requested:[stage("v","video_review")],results:[r]},s=r.checks.video_source_policy;
 s.ai_generated=true;assert.throws(()=>assess(q),/no AI video/);
 s.ai_generated=false;s.no_added_music=false;assert.throws(()=>assess(q),/no added audio or music/);
 s.no_added_music=true;s.audio_mode="original_nature";s.audio_streams=1;assert.throws(()=>assess(q),/original natural sound/);
 s.nature_audio_listened=true;s.music_absent=true;s.original_audio_source_sha256s=[fixtureHash];assert.equal(assess(q).status,"ready");
});
test("superseded name and slogan block final media",()=>{
 const r=pass("i","image"),q={requested:[stage("i","image")],results:[r]},s=r.checks.brand_and_readability;
 s.public_name="YOURSANCTUARY";assert.throws(()=>assess(q),/approved public name/);
 s.public_name="Твое пространство";s.forbidden_slogan_absent=false;assert.throws(()=>assess(q),/obsolete slogan/);
});
test("catalog check and independent concrete observations required",()=>{
 const r=pass("i","image"),q={requested:[stage("i","image")],results:[r]};
 delete r.checks.catalog_uniqueness;assert.equal(assess(q).status,"blocked");
 r.checks.catalog_uniqueness=pass("i","image").checks.catalog_uniqueness;delete r.checks.independent_art_review.individual_observations;assert.throws(()=>assess(q),/concrete observations/);
});
test("catalog rejects cross-media source, story, scene and exact duplicates; permits owner revision",async()=>{
 const {validateCatalog,validateAppend}=await import("./material-catalog.mjs");
 const a={id:"one",task_ref:"1",kind:"image",purpose:"organic",status:"accepted",artifact_sha256:"a".repeat(64),delivery_url:"u1",title:"A",story_key:"rainy walk",scene_key:"window",description:"fixture",source_sha256s:["b".repeat(64)],source_refs:["https://a.example/1"]};
 const b={...a,id:"two",task_ref:"2",kind:"video_review",artifact_sha256:"c".repeat(64),delivery_url:"u2",story_key:"forest journey",scene_key:"bridge",source_sha256s:["d".repeat(64)],source_refs:["https://b.example/2"]};
 const first={version:1,legacy_uninspected:[],entries:[a]},both={...first,entries:[a,b]};
 assert.equal(validateAppend(first,both),true);
 for(const patch of [{artifact_sha256:a.artifact_sha256},{source_sha256s:a.source_sha256s},{source_refs:["https://a.example/1?x=2"]},{story_key:"RAINY WALK"},{scene_key:a.scene_key}]) assert.throws(()=>validateCatalog({...first,entries:[a,{...b,...patch}]}));
 assert.throws(()=>validateAppend(both,first),/append-only/);
 assert.equal(validateCatalog({...first,entries:[a,{...a,id:"revision",task_ref:"3",artifact_sha256:"e".repeat(64),delivery_url:"u3",revision_of:"one",owner_requested_revision:true}]}),true);
});
test("ordinary text cannot bypass media delivery gate",async()=>{
 const {validateDelivery}=await import("./delivery-gate.mjs");assert.throws(()=>validateDelivery("https://chatgpt.com/library?file_id=libfile_example&account_id=personal",null,null),/MEDIA protocol/);
});

test("ready text and new constructive blockers require exact receipt",async()=>{const {validateDelivery,bodyHash}=await import("./delivery-gate.mjs");const body="Теплый зимний свет.",r=pass("t","text"),report={requested:[stage("t","text")],results:[r],body_sha256:bodyHash(body)};assert.throws(()=>validateDelivery(body,null,null,"1"),/exact accepted/);assert.equal(validateDelivery(body,report,null,"1"),true);assert.throws(()=>validateDelivery(body+"!",report,null,"1"),/exact accepted/);assert.throws(()=>validateDelivery("Блокер: недоступен источник.",null,null,"1"),/Decision requires receipt/);});


// Synthetic receipts only; never media production or external delivery.
const artReport=kind=>({requested:[stage("m",kind)],results:[pass("m",kind)]});
const art=report=>report.results[0].checks.independent_art_review;
for (const kind of ["image","video_review"]) {
 test(kind+": weighted scores tolerate 5–8, reject fatal or unknown scores and enforce exact threshold",()=>{
  for(const key of ART_CRITERIA[kind]){
   const q=artReport(kind),a=art(q);
   assert.equal(assess(q).status,"ready");
   for(const k of ART_CRITERIA[kind])a.artistic_scores[k]=10;
   for(const value of [1,2,3,4,0,11,9.5,"9","unknown",null,undefined]){
    a.artistic_scores[key]=value;assert.throws(()=>assess(q),/Artistic score|Fatal artistic score/);
   }
   for(const value of [5,6,7,8]){a.artistic_scores[key]=value;assert.equal(assess(q).status,"ready");}
   a.artistic_scores[key]=9;assert.equal(assess(q).status,"ready");
   delete a.artistic_scores[key];assert.throws(()=>assess(q),/all applicable artistic scores/);
  }
 });
 test(kind+": missing score record, observation, inspection or zero-defect evidence blocks",()=>{
  for(const key of ["artistic_scores","artifact_inspected","critical_defects","text_visible"]){
   const q=artReport(kind);delete art(q)[key];assert.throws(()=>assess(q));
  }
  for(const key of [...ART_CRITERIA[kind],"style"]){
   for(const value of ["", "unknown", "pass", "проверено", undefined]){
    const q=artReport(kind);art(q).individual_observations[key]=value;assert.throws(()=>assess(q),/concrete observations/);
   }
  }
  const q=artReport(kind);art(q).critical_defects=1;assert.throws(()=>assess(q),/zero critical defects/);
 });
 test(kind+": typography exemption requires corroborated absence of all text",()=>{
  const q=artReport(kind),a=art(q),r=q.results[0];
  a.artistic_scores.typography=null;assert.throws(()=>assess(q),/Artistic score/);
  a.text_visible=false;assert.throws(()=>assess(q),/consistently/);
  r.checks.typography_mobile.text_visible=false;
  assert.throws(()=>assess(q),/corroborated absence/);
  r.checks.brand_and_readability.public_name_visible=false;
  r.checks.owner_benchmark.export_metrics.title_bbox_pct=null;
  r.checks.owner_benchmark.export_metrics.no_title_reason="Fixture has no text of any kind";
  Object.assign(r.checks.typography_mobile,{required:false,owner_no_text:true,authored_title:"",observed_title:"",owner_exception:"без текста"});
  a.individual_observations.typography="Full fixture inspected, no visible letters or titles";
  assert.equal(assess(q).status,"ready");
 });
 test(kind+": exact delivery gate blocks weak or missing artistic evidence and accepts strong fixtures", async()=>{
  const {validateDelivery,bodyHash}=await import("./delivery-gate.mjs");
  const url="https://chatgpt.com/library?file_id=libfile_fixture&account_id=personal";
  const q=artReport(kind),r=q.results[0],a=art(q);
  const body=(kind==="image"?"MEDIA_IMAGE: ":"MEDIA_VIDEO: ")+url;
  q.body_sha256=bodyHash(body);r.delivery_url=url;
  if(kind==="video_review"){
   q.requested.push(stage("h","video_handoff"));q.results.push({...pass("h","video_handoff"),delivery_url:url});
  }
  const catalog={version:1,legacy_uninspected:[],entries:[{id:r.catalog_id,task_ref:"1",kind,purpose:"ad",status:"accepted",artifact_sha256:fixtureHash,delivery_url:url,title:"Fixture",story_key:"fixture story",scene_key:"fixture scene",description:"fixture",source_sha256s:[fixtureHash],source_refs:[kind==="image"?"https://a.example/photo":"https://a.example/video"]}]};
  if(kind==="video_review"){catalog.entries[0].source_refs.unshift("https://a.example/second");catalog.entries[0].source_sha256s.unshift("b".repeat(64));}
  assert.equal(validateDelivery(body,q,catalog,"1"),true);
  for(const key of ART_CRITERIA[kind]){
   a.artistic_scores[key]=8;assert.equal(validateDelivery(body,q,catalog,"1"),true);
   a.artistic_scores[key]=4;assert.throws(()=>validateDelivery(body,q,catalog,"1"),/Fatal artistic score/);
   a.artistic_scores[key]=9;
   const saved=a.individual_observations[key];delete a.individual_observations[key];
   assert.throws(()=>validateDelivery(body,q,catalog,"1"),/concrete observations/);
   a.individual_observations[key]=saved;
  }
  delete a.artistic_scores;assert.throws(()=>validateDelivery(body,q,catalog,"1"),/all applicable artistic scores/);
 });
}
test("both exact owner-rejected trial artifacts stay blocked with synthetic perfect review",()=>{
 const hashes=["2ba2c9f7a552e1a63a41e7b1f7f94b548b7710ad254b08ae888872973c33d889","9fc4b5a5ba4a2ac611b0f3739830b4ec1b22d8e93fe838d08e0c3fb2a54ee26e"];
 for(const [i,kind] of ["image","video_review"].entries()){
  const q=artReport(kind),r=q.results[0];r.artifact_sha256=hashes[i];art(q).design.artifact_sha256=r.artifact_sha256;
  for(const c of Object.values(r.checks))if(c.reviewed_sha256)c.reviewed_sha256=r.artifact_sha256;
  for(const k of ART_CRITERIA[kind])art(q).artistic_scores[k]=10;
  const verdict=assess(q);assert.equal(verdict.status,"blocked");assert.equal(verdict.stages[0].issues[0].check,"owner_decision");
 }
});

test("owner calibration: absent or empty reference permits scores 5–8; nonempty restores exact thresholds", async()=>{
 const {mkdtempSync, mkdirSync, copyFileSync, writeFileSync, rmSync}=await import("node:fs");
 const {tmpdir}=await import("node:os");
 const {join}=await import("node:path");
 const {pathToFileURL}=await import("node:url");
 const {spawnSync}=await import("node:child_process");
 const dir=mkdtempSync(join(tmpdir(),"ys-quality-calibration-"));
 try {
  const gate=join(dir,"quality-gate.mjs"), reference=join(dir,"owner-reference.json"), report=join(dir,"report.json");
  mkdirSync(join(dir,"design-system","v3"),{recursive:true});
  copyFileSync(new URL("./quality-gate.mjs",import.meta.url),gate);
  copyFileSync(new URL("./design-system/v3/tokens.json",import.meta.url),join(dir,"design-system","v3","tokens.json"));
  const {assess:isolatedAssess}=await import(pathToFileURL(gate).href);
  const cli=q=>{
   writeFileSync(report,JSON.stringify(q));
   return spawnSync(process.execPath,[gate,report],{encoding:"utf8",cwd:tmpdir()});
  };
  for(const state of ["absent","empty","whitespace","present"]){
   if(state!=="absent")writeFileSync(reference,state==="empty"?"":state==="whitespace"?"  \n":"fixture owner reference");
   for(const kind of ["image","video_review"]){
    const q=artReport(kind),a=art(q);
    for(const k of ART_CRITERIA[kind])a.artistic_scores[k]=5;
    if(state==="present"){
     assert.throws(()=>isolatedAssess(q),/Weighted artistic score below/);
     assert.equal(cli(q).status,1);
    }else{
     assert.equal(isolatedAssess(q).stages[0].state,"accepted");
     const result=cli(q);assert.equal(result.status,0,result.stderr);
     assert.equal(JSON.parse(result.stdout).stages[0].state,"accepted");
    }
    a.artistic_scores.meaning=4;
    assert.throws(()=>isolatedAssess(q),/Fatal artistic score/);
    assert.equal(cli(q).status,1);
    a.artistic_scores.meaning=10;
    a.critical_defects=1;
    assert.throws(()=>isolatedAssess(q),/zero critical defects/);
    assert.equal(cli(q).status,1);
   }
  }
  const photo=artReport("image"),a=art(photo);
  Object.assign(a.artistic_scores,{meaning:8,composition:9,typography:9,realism:8,color:8,originality:9});
  assert.equal(isolatedAssess(photo).status,"ready");
  a.artistic_scores.color=7;assert.throws(()=>isolatedAssess(photo),/Weighted artistic score below 8.5/);
  const v=artReport("video_review"),b=art(v);
  Object.assign(b.artistic_scores,{meaning:8,composition:8,typography:8,realism:8,color:8,originality:8,dramaturgy:8,ending:8});
  assert.equal(isolatedAssess(v).status,"ready");
  b.artistic_scores.ending=7;assert.throws(()=>isolatedAssess(v),/Weighted artistic score below 8:/);
 } finally {rmSync(dir,{recursive:true,force:true});}
});


test("ImageGen bridge must independently inspect stock exhaustion and both exact generated alternatives",()=>{
 const r=pass("i","image"), q={requested:[stage("i","image")],results:[r],imagegen_bridge_version:1};
 const s=r.checks.image_source_search;s.route="imagegen";s.fallback_authorized=true;s.fallback_reason="Three stock rounds failed";s.search_rounds=3;
 s.searches[0].search_round=1;s.searches[1].search_round=2;
 s.searches.push({...s.searches[1],search_round:3,query:"morning fog"});
 const rejected=s.searches[0].candidates[0];rejected.disposition="rejected";rejected.reason="Wrong season";rejected.source_inspection={inspected:true,usable:false,real_camera:true,third_party_rights_risk:false,source_sha256:rejected.downloaded_sha256};
 const refs=["https://github.com/example/repo/blob/abc/source-1.png","https://github.com/example/repo/blob/abc/source-2.png"];
 const ins=refs.map((source_url,i)=>({source_url,source_sha256:(i?"b":"a").repeat(64),generated_source:true,real_camera:false,inspected:true,usable:true,photo_realism:true,third_party_rights_risk:false,reviewer_ref:"fixture",observation:"specific original fixture"}));
 Object.assign(r.checks.production_preflight,{source_inspections:ins,candidate_refs:refs,selected_source_ref:refs[0]});
 Object.assign(r.checks.source_and_rights,{generated_by:"chatgpt_imagegen",generated_original:true,source_sha256:ins[0].source_sha256,source_url:refs[0],third_party_rights_risk:false});
 delete r.checks.source_and_rights.license_url;
 assert.equal(assess(q).status,"ready");
 ins[0].photo_realism=false;assert.throws(()=>assess(q),/chosen original must pass/);ins[0].photo_realism=true;
 rejected.source_inspection.usable=true;assert.throws(()=>assess(q),/independently rejected/);rejected.source_inspection.usable=false;
 ins.pop();assert.throws(()=>assess(q),/Both ImageGen candidates/);
});

for(const kind of ["image","video_review"]){
 test(kind+" MDS 3 rejects stale, missing, mismatched and unknown decisions even at 10/10",()=>{
   for(const change of [a=>delete a.design,a=>a.design.version="2.0",a=>a.design.standard_sha256=fixtureHash,
    a=>a.design.artifact_sha256="b".repeat(64),a=>a.design.purpose="organic",a=>a.design_verdict="unknown",
    a=>a.design_verdict="fail",a=>a.issues=["visible defect"],a=>a.design[kind==="image"?"contrast":"cuts"]=[]]){
    const q=artReport(kind),a=art(q);
    for(const key in a.artistic_scores)a.artistic_scores[key]=10;
    change(a);
    assert.throws(()=>assess(q),/MDS 3/);
   }
 });
 test(kind+" MDS rejects title outside the visible area",()=>{
   const q=artReport(kind);
   q.results[0].checks.owner_benchmark.export_metrics.title_bbox_pct=[1,30,30,10];
   assert.throws(()=>assess(q),/MDS 3/);
 });
}

test("publishing package and handoff require accepted exact media",()=>{
 const q=artReport("video_review");
 q.requested.push(stage("txt","text"),stage("pub","publishing_draft"),stage("h","video_handoff"));
 const draft=pass("pub","publishing_draft");
 q.results.push(pass("txt","text"),draft,pass("h","video_handoff"));
 assert.equal(assess(q).status,"partial");
 draft.checks.exact_media_and_rights.artifact_sha256s=[fixtureHash];
 assert.equal(assess(q).status,"ready");
 q.results[3].artifact_sha256="f".repeat(64);
 assert.equal(assess(q).status,"partial");
 q.results[0].checks.temporal_review={status:"unknown",evidence:"no review"};
 assert.equal(assess(q).stages[2].state,"blocked");
});

test("carousel requires every slide plus the independently reviewed order",()=>{
 const ids=["c","i","j","p"],kinds=["text","image","image","publishing_draft"];
 const q={requested:ids.map((id,i)=>stage(id,kinds[i])),results:ids.map((id,i)=>pass(id,kinds[i]))};
 const second="c".repeat(64),r=q.results[2],p=q.results[3];delete p.artifact_sha256;
 r.artifact_sha256=second;
 for(const c of Object.values(r.checks))if(c.reviewed_sha256)c.reviewed_sha256=second;
 r.checks.independent_art_review.design.artifact_sha256=second;
 const x=p.checks.exact_media_and_rights;
 x.format="carousel";x.artifact_sha256s=[fixtureHash,second];
 assert.equal(assess(q).stages[3].state,"blocked");
 x.series_review={verdict:"pass",reviewer_kind:"separate_agent",reviewer_ref:"r",standard_sha256:DESIGN_HASH,observation:"The close shot leads to the wide shot.",order:[fixtureHash,second]};
 assert.equal(assess(q).status,"ready");
 x.artifact_sha256s.reverse();
 assert.equal(assess(q).stages[3].state,"blocked");
});

test("one inspected licensed original still needs two providers and the exact selected hash",()=>{
 const q=artReport("image"), c=q.results[0].checks, search=c.image_source_search;
 const source={source_url:search.selected_url,source_sha256:search.source_sha256};
 Object.assign(c.source_and_rights,source);
 Object.assign(c.production_preflight,{candidate_refs:[source.source_url],selected_source_ref:source.source_url,
   source_inspections:[{...source,inspected:true,usable:true,real_camera:true,third_party_rights_risk:false,
     reviewer_ref:"review-1",observation:"Natural light across the lake."}]});
 assert.equal(assess(q).status,"ready");
 const inspection=c.production_preflight.source_inspections[0];
 inspection.source_sha256="a".repeat(64)===source.source_sha256?"b".repeat(64):"a".repeat(64);
 assert.throws(()=>assess(q),/Single licensed/);
 inspection.source_sha256=source.source_sha256;
 search.searches.pop();
 assert.throws(()=>assess(q),/two completed/);
});

test("Reel subtitle must match independent mobile reading",()=>{
 const q=artReport("video_review"), c=q.results[0].checks;
 c.typography_mobile.authored_lines={visible_title:"Первый свет",visible_subtitle:"За окном",public_name:"Твое пространство"};
 Object.assign(c.independent_art_review,c.typography_mobile.authored_lines);
 assert.equal(assess(q).status,"ready");
 c.independent_art_review.visible_subtitle="За стеклом";
 assert.throws(()=>assess(q),/transcription/);
});
