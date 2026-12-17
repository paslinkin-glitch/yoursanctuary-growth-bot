import { createHash } from "node:crypto";
const designBytes=readFileSync(new URL("./design-system/v3/tokens.json",import.meta.url));
export const DESIGN_HASH=createHash("sha256").update(designBytes).digest("hex");
const standard=JSON.parse(designBytes);

function validateDesign(r,kind,art) {
  const d=art.design, c=r.checks, m=c.owner_benchmark?.export_metrics;
  checked(d && standard.version==="3.0" && d.version===standard.version &&
    d.standard_sha256===DESIGN_HASH && d.artifact_sha256===r.artifact_sha256 &&
    d.kind===kind && d.purpose===c.production_preflight?.purpose &&
    art.design_verdict==="pass" && art.passed===true && Array.isArray(art.issues) && !art.issues.length,
    "MDS 3.0: required independent verdict, version, purpose and exact file");
  const video=kind==="video_review";
  if(!video)validatePhotoTypography(r);
  const [w,h]=m?.dimensions??[];
  checked(w===1080 && (h===1920 || (!video && h===1350)), "MDS 3.0: wrong export size");
  if(art.text_visible){
    checked(Array.isArray(m.title_bbox_pct)&&m.title_bbox_pct.length===4,"MDS 3.0: missing text bounds");
    const [x,y,a,b]=m.title_bbox_pct??[];
    const edge=video?[standard.reel.left,standard.reel.top,standard.reel.right,standard.reel.bottom]:[80,80,80,80];
    checked([x,y,a,b].every(Number.isFinite)&&a>0&&b>0&&
      x*w/100>=edge[0]-.1&&y*h/100>=edge[1]-.1&&
      (100-x-a)*w/100>=edge[2]-.1&&(100-y-b)*h/100>=edge[3]-.1,
      "MDS 3.0: typography outside safe area");
  }
  if(video){
    const lines=c.typography_mobile?.authored_lines;
    if (lines) {
      const normalize=s=>s.normalize("NFKC").trim().replace(/\s+/gu," ").toLowerCase();
      checked(c.typography_mobile.reviewed_sha256===r.artifact_sha256 &&
        ["visible_title","visible_subtitle","public_name"].every(k=>typeof lines[k]==="string" &&
          (!lines[k] || (nonempty(art[k]) && normalize(lines[k])===normalize(art[k])))),
        "Reel mobile transcription does not match the authored lines");
    }
    const time=c.temporal_review?.duration_seconds;
    const sources=c.video_source_policy?.source_clips;
    checked(time>=standard.reel.seconds[0] && time<=standard.reel.seconds[1] &&
      d.shots>=standard.reel.shots[0] && d.shots<=standard.reel.shots[1] &&
      d.shots===sources?.length && new Set(sources.map(s=>s.sha256)).size===d.shots &&
      Array.isArray(d.cuts)&&d.cuts.length===d.shots-1&&
      [...d.cuts,time].every((t,i)=>Number.isFinite(t)&&t-(i?d.cuts[i-1]:0)>=.96),
      "MDS 3.0: duration, unique sources or cut coverage");
  } else if(art.text_visible){
    checked(c.typography_mobile.type_layout===d.layout && ["upper_left","lower_left","upper_right","lower_right","middle_left","center","upper_center"].includes(d.layout) &&
      JSON.stringify(c.typography_mobile.text_contrast_p10)===JSON.stringify(d.contrast)&&
      Array.isArray(d.contrast)&&d.contrast.length>0&&d.contrast.every(v=>Number.isFinite(v)&&v>=3&&v<=21),
      "MDS 3.0: missing layout or insufficient measured contrast");
  }
}
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

// Structural acceptance gate. Actual evidence must be inspected by the agent.
// Owner-confirmed calibration, not an artistic score. Keep exact rejected versions immutable.
export const OWNER_BENCHMARK_ACCOUNT = "goodmorning_helen"; // owner-selected external artistic reference, never an earlier YS export
export const OWNER_REJECTED_SHA256 = Object.freeze([
  "b6bcb358a1e1b1301d9f48909fbcc58d379269e499ed882881c2176de12e0d12", // YS_ZA_STEKLOM_INSTAGRAM.png
  "2ba2c9f7a552e1a63a41e7b1f7f94b548b7710ad254b08ae888872973c33d889", // 318525762 image
  "9fc4b5a5ba4a2ac611b0f3739830b4ec1b22d8e93fe838d08e0c3fb2a54ee26e" // 318525762 video
]);
const mediaKinds = new Set(["image", "video_review"]);
export const REQUIRED_CHECKS = Object.freeze({
  text: ["intent_and_brand", "facts_and_originality", "language_and_format"],
  image: ["catalog_uniqueness", "image_source_search", "production_preflight", "owner_benchmark", "actual_file_and_dimensions", "source_and_rights", "visual_quality", "anatomy_and_interaction", "brand_and_readability", "typography_mobile", "reference_calibration", "art_direction_and_compositing", "independent_art_review", "delivery_link"],
  video_brief: ["intent_and_concept", "shot_plan_and_brand", "reference_calibration", "source_and_approval_conditions"],
  video_review: ["catalog_uniqueness", "video_source_policy", "production_preflight", "owner_benchmark", "temporal_review", "exact_file_and_full_review", "technical_format_and_audio", "final_execution_review", "dramaturgy_and_editing", "color_and_realism", "brand_and_readability", "typography_mobile", "reference_calibration", "screen_continuity_and_compositing", "independent_art_review", "rights_and_sources"],
  video_handoff: ["exact_file_and_version", "access_and_private_link"],
  analytics: ["source_and_period", "calculation_and_denominator", "limitations_and_next_action"],
  publishing_draft: ["exact_media_and_rights", "channel_and_caption", "private_draft_package"],
  publication_connectivity: ["read_only_check", "current_account_identity", "current_verified_status"],
  other: ["intent", "actual_result", "limitations_and_delivery"]
});
const validSha256 = (s) => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const nonempty = (s) => typeof s === "string" && s.trim().length > 0;
function validVisualMetrics(m) {
  if (!m || !Array.isArray(m.dimensions) || m.dimensions.length !== 2 || !m.dimensions.every(n => Number.isInteger(n) && n > 0)) return false;
  const p = m.luma_p10_p50_p90;
  if (!Array.isArray(p) || p.length !== 3 || !p.every(n => Number.isFinite(n) && n >= 0 && n <= 255) || p[0] > p[1] || p[1] > p[2]) return false;
  const b = m.title_bbox_pct;
  if (b === null) return nonempty(m.no_title_reason);
  return Array.isArray(b) && b.length === 4 && b.every(n => Number.isFinite(n) && n >= 0 && n <= 100) && b[2] > 0 && b[3] > 0 && b[0]+b[2] <= 100.1 && b[1]+b[3] <= 100.1;
}
function checked(condition, message) { if (!condition) throw new Error(message); }

// OPERATOR 3.1 §§6.1–6.2: always veto fatal defects; enforce the weighted threshold after owner calibration.
function hasOwnerReference() {
  try {
    return readFileSync(new URL("./owner-reference.json", import.meta.url), "utf8").trim().length > 0;
  } catch (error) {
    if (error.code === "ENOENT") return false;
    throw error; // Unexpected filesystem errors must not silently relax the gate.
  }
}
const COMMON_ART_CRITERIA = ["meaning", "composition", "typography", "realism", "color", "originality"];
export const ART_CRITERIA = Object.freeze({
  image: Object.freeze([...COMMON_ART_CRITERIA]),
  video_review: Object.freeze([...COMMON_ART_CRITERIA, "dramaturgy", "ending"])
});
export const ART_WEIGHTS = Object.freeze({
  image: Object.freeze({meaning:25, composition:20, typography:15, realism:15, color:10, originality:15}),
  video_review: Object.freeze({meaning:20, composition:15, typography:10, realism:15, color:10, originality:10, dramaturgy:15, ending:5})
});
const concreteObservation = s => nonempty(s) && s.trim().length >= 12 &&
  !/^(?:pass|ok|unknown|n\/?a|none|not applicable|проверено|норма|неизвестно|нет данных|не применимо|соответствует)[.!\s]*$/iu.test(s.trim());

function validateArtScores(check, r, kind) {
  checked(check.artifact_inspected === true && check.critical_defects === 0,
    "Independent art review requires actual inspection and zero critical defects");
  const criteria = ART_CRITERIA[kind];
  const observations = check.individual_observations;
  checked(observations && [...criteria, "style"].every(k => concreteObservation(observations[k])),
    "Independent art review requires concrete observations for every criterion and style");
  const scores = check.artistic_scores;
  checked(scores && typeof scores === "object" && !Array.isArray(scores) &&
    Object.keys(scores).length === criteria.length && criteria.every(k => Object.hasOwn(scores, k)),
    "Independent art review requires exactly all applicable artistic scores");
  checked(typeof check.text_visible === "boolean" &&
    (r.checks.typography_mobile?.status !== "pass" || r.checks.typography_mobile.text_visible === check.text_visible),
    "Typography evidence must explicitly and consistently identify visible text");
  if (!check.text_visible) {
    checked(r.checks.brand_and_readability?.public_name_visible === false &&
      r.checks.owner_benchmark?.export_metrics?.title_bbox_pct === null &&
      scores.typography === null,
      "Typography may be not applicable only with corroborated absence of text");
  }
  let weighted=0, weight=0;
  for (const key of criteria) {
    if (key === "typography" && !check.text_visible) continue;
    checked(Number.isInteger(scores[key]) && scores[key] >= 1 && scores[key] <= 10,
      "Artistic score must be an integer 1–10: " + key);
    checked(scores[key] >= 5, "Fatal artistic score (1–4): " + key);
    const w=ART_WEIGHTS[kind][key]; weighted+=scores[key]*w; weight+=w;
  }
  const minimum = kind === "video_review" ? 8 : 8.5;
  if (hasOwnerReference()) {
    checked(weighted >= minimum * weight, "Weighted artistic score below " + minimum + ": " + (weighted/weight));
  }
}

// Fail closed if source search has not been recorded before rendering/generation.
// A structural receipt is not proof that the agent actually inspected a photo.
const httpsRef = s => typeof s === "string" && /^https:\/\/[^\s]+$/.test(s);
const host = s => { try { return new URL(s).hostname.replace(/^www\./, ""); } catch { return ""; } };
// The discovery URL is Openverse but the linked asset must be from the named
// upstream stock provider. Do not allow arbitrary cross-host search evidence.
const upstreamPhotoHosts = Object.freeze({stocksnap:"stocksnap.io",wordpress:"wordpress.org",flickr:"flickr.com"});
const searchHost = s => {
  const h=host(s.search_url);
  if(h==="api.unsplash.com"){
    try {
      const u=new URL(s.search_url);
      if(u.pathname!=="/search/photos" || u.searchParams.get("query")!==s.query)return "";
      return "unsplash.com";
    } catch{return "";}
  }
  if(h!=="api.openverse.org")return h;
  try {
    const u=new URL(s.search_url),provider=s.provider.trim().toLowerCase();
    if(u.pathname!=="/v1/images/" || u.searchParams.get("source")!==provider ||
       u.searchParams.get("license")!=="cc0" || u.searchParams.get("q")!==s.query)return "";
    return upstreamPhotoHosts[provider] || "";
  } catch{return "";}
};
export function validateImageSearch(c, generationOnly = false) {
  checked(c && c.status === "pass" && nonempty(c.evidence), "Source search requires real evidence");
  checked(["licensed_photo", "imagegen"].includes(c.route), "Image source route must be explicit");
  checked(c.completed_before_production === true, "Source search must precede production");
  checked(Array.isArray(c.searches) && c.searches.length >= 2 &&
    c.searches.every(s => nonempty(s.provider) && httpsRef(s.search_url) && nonempty(s.query) &&
      s.completed === true && nonempty(s.observation) && searchHost(s) && Array.isArray(s.candidates) &&
      s.candidates.every(a => httpsRef(a.url) && host(a.url) === searchHost(s) &&
        ["eligible", "rejected"].includes(a.disposition) && nonempty(a.reason) &&
        (a.disposition !== "eligible" || (a.inspected === true && validSha256(a.downloaded_sha256) &&
          httpsRef(a.license_url) && nonempty(a.author) && a.commercial_and_adaptation_allowed === true)))),
      "Search receipt requires two completed documented searches with inspected, licensed eligible candidates or explicit rejection reasons");
  checked(new Set(c.searches.map(s => searchHost(s))).size >= 2 &&
    new Set(c.searches.map(s => s.provider.trim().toLowerCase())).size >= 2,
    "Search at least two different licensed photo providers");
  const eligible = c.searches.flatMap(s => s.candidates).filter(a => a.disposition === "eligible");
  if (c.route === "licensed_photo") {
    checked(!generationOnly, "ImageGen is not allowed on the licensed-photo route");
    checked(eligible.some(a => a.url === c.selected_url && a.downloaded_sha256 === c.source_sha256),
      "Selected photograph must be a downloaded, inspected, rights-verified eligible result");
  } else {
    if(c.search_rounds===3){
      checked(new Set(c.searches.map(s=>s.search_round)).size===3 && [1,2,3].every(i=>c.searches.some(s=>s.search_round===i)), "ImageGen bridge requires three completed search rounds");
      checked(c.searches.flatMap(s=>s.candidates).every(a=>!a.downloaded_sha256 || (a.inspected===true && a.source_inspection?.inspected===true &&
        a.source_inspection.source_sha256===a.downloaded_sha256 && typeof a.source_inspection.usable==="boolean" &&
        typeof a.source_inspection.real_camera==="boolean" && typeof a.source_inspection.third_party_rights_risk==="boolean" &&
        !(a.source_inspection.usable&&a.source_inspection.real_camera&&!a.source_inspection.third_party_rights_risk))),
        "Downloaded stock candidates must be independently rejected, not merely omitted");
    }
    checked(eligible.length === 0, "ImageGen forbidden: a suitable licensed photograph was found");
    checked(nonempty(c.fallback_reason) && c.fallback_authorized === true,
      "ImageGen requires a documented unsuccessful search and permitted free fallback");
  }
  return true;
}


// New owner-approved policy is enforced for current photo production; historical receipts remain readable.
function validatePhotoTypography(r) {
  const c=r.checks.typography_mobile, art=r.checks.independent_art_review, bbox=r.checks.owner_benchmark?.export_metrics?.title_bbox_pct;
  checked(c?.status==="pass" && c.policy==="photo_title_v1" && typeof c.required==="boolean" &&
    typeof c.owner_no_text==="boolean" && c.required!==c.owner_no_text && c.reviewed_sha256===r.artifact_sha256,
    "New photo requires explicit editorial typography policy evidence");
  const norm=s=>String(s||"").normalize("NFKC").trim().toLowerCase().replace(/\s+/gu," ");
  if(c.required){
    checked(c.text_visible===true&&art?.text_visible===true&&Number.isInteger(art.artistic_scores?.typography)&&
      nonempty(c.authored_title)&&nonempty(c.observed_title)&&norm(c.authored_title)===norm(c.observed_title)&&
      c.mobile_readable===true&&nonempty(c.type_layout)&&Array.isArray(bbox)&&bbox[2]>0&&bbox[3]>0,
      "Mandatory photo title missing, not transcribed or unreadable at mobile scale");
  }else{
    checked(nonempty(c.owner_exception)&&/без\s+(?:(?:каких[- ]либо|любых|всяких)\s+)?(?:текста|надпис(?:и|ей)|типографики|титр(?:а|ов)|заголовк(?:а|ов))|никак(?:ого|их|ой)\s+(?:текста|надписей|типографики|титров|заголовков)|не\s+(?:добавляй(?:те)?|накладывай(?:те)?|используй(?:те)?|пиши(?:те)?)\s+(?:на\s+(?:фото|изображении|картинке)\s+)?(?:текст|надписи|типографику|титры|заголовок)/iu.test(c.owner_exception)&&
      c.text_visible===false&&art?.text_visible===false&&bbox===null&&!nonempty(c.authored_title)&&!nonempty(c.observed_title),
      "A text-free photo requires the owner's explicit exception and corroborated absence");
  }
}

export function assess(report,{requirePhotoTypography=false}={}) {
  checked(report && Array.isArray(report.requested) && report.requested.length > 0, "requested must be a nonempty stage list");
  checked(Array.isArray(report.results), "results must be an array");
  const ids = new Set();
  const expected = new Map();
  for (const s of report.requested) {
    checked(s && nonempty(s.id) && Object.hasOwn(REQUIRED_CHECKS, s.kind), "unknown or missing stage id/kind");
    checked(!ids.has(s.id), "duplicate requested stage: " + s.id);
    ids.add(s.id); expected.set(s.id, s.kind);
  }
  const byId = new Map();
  for (const r of report.results) {
    checked(r && expected.has(r.id) && !byId.has(r.id), "unexpected or duplicate result");
    checked(Number.isInteger(r.attempts) && r.attempts >= 0 && r.attempts <= 2, "attempts outside stage limit");
    checked(r.checks && typeof r.checks === "object" && !Array.isArray(r.checks), "checks must be an object");
    const kind = expected.get(r.id);
    if (mediaKinds.has(kind) && Object.values(r.checks).some(c => c?.status === "pass")) {
      checked(validSha256(r.artifact_sha256), "Exact artifact SHA-256 is required");
    }
    for (const [key, check] of Object.entries(r.checks)) {
      checked(REQUIRED_CHECKS[expected.get(r.id)].includes(key), "unexpected check: " + key);
      checked(check && ["pass", "fail", "unknown"].includes(check.status) && nonempty(check.evidence), "check must have explicit status and evidence/reason: " + key);
      if (key === "image_source_search" && check.status === "pass") validateImageSearch(check);
      if (key === "catalog_uniqueness" && check.status === "pass") {
        checked(nonempty(r.catalog_id) && check.catalog_id === r.catalog_id && check.catalog_checked_before_production === true &&
          check.cross_format_compared === true && check.no_duplicate_story_or_scene === true &&
          check.same_artistic_language === true && nonempty(check.comparison_observation),
          "Catalog and cross-format originality must be verified before production");
      }
      if (key === "video_source_policy" && check.status === "pass") {
        checked(check.reviewed_sha256 === r.artifact_sha256 && Array.isArray(check.source_clips) && check.source_clips.length > 0 &&
          check.source_clips.every(s => validSha256(s.sha256) && httpsRef(s.source_url) && httpsRef(s.license_url) &&
            nonempty(s.author) && s.real_camera === true && s.commercial_and_adaptation_allowed === true && s.inspected === true) &&
          check.ai_generated === false && check.animated_photo === false && check.no_added_music === true && check.no_added_audio === true,
          "Video requires real inspected licensed camera footage, no AI video, no animated photo, no added audio or music");
        checked(check.audio_checked === true && ["silent","original_nature"].includes(check.audio_mode) &&
          (check.audio_mode==="silent" ? check.audio_streams===0 : check.audio_streams===1 &&
            check.nature_audio_listened === true && check.music_absent === true &&
            Array.isArray(check.original_audio_source_sha256s) && check.original_audio_source_sha256s.length>0 &&
            check.original_audio_source_sha256s.every(h=>check.source_clips.some(s=>s.sha256===h))),
          "Audio must be silent or verified original natural sound from the selected clips");
      }
      if (key === "brand_and_readability" && mediaKinds.has(kind) && check.status === "pass") {
        checked(check.reviewed_sha256===r.artifact_sha256 && check.forbidden_slogan_absent===true &&
          check.legacy_logo_absent===true && typeof check.public_name_visible==="boolean" &&
          (!check.public_name_visible || check.public_name==="Твое пространство") && nonempty(check.observation),
          "Final file must use the approved public name when visible, no obsolete slogan or logo");
      }
      if (key === "anatomy_and_interaction" && check.status === "pass") {
        checked(check.reviewed_sha256 === r.artifact_sha256 && check.full_and_detail_inspected === true &&
          typeof check.people_visible === "boolean" && typeof check.hands_visible === "boolean" &&
          typeof check.fingers_visible === "boolean" && typeof check.object_contact_visible === "boolean" &&
          check.critical_defects === 0 && nonempty(check.observation),
          "Anatomy gate needs exact final image, full/detail inspection and zero critical defects");
        checked((!check.hands_visible || check.people_visible) && (!check.fingers_visible || check.hands_visible) &&
          (!check.object_contact_visible || check.people_visible), "Inconsistent visible anatomy");
        for (const [visible, result] of [[check.people_visible,check.body],[check.hands_visible,check.hands],
          [check.fingers_visible,check.fingers],[check.object_contact_visible,check.object_contact]]) {
          checked(result === (visible ? "pass" : "not_visible"), "Visible anatomy or object interaction must actually pass; absent details must be marked not_visible");
        }
      }
      if (key === "production_preflight" && check.status === "pass") {
        checked(["ad", "organic"].includes(check.purpose), "Preflight requires the actual content purpose");
        const search = r.checks.image_source_search;
        const single = kind === "image" && search?.route === "licensed_photo" &&
          search.status === "pass" && check.candidate_refs?.length === 1;
        if (single) {
          const ins = check.source_inspections?.[0], rights = r.checks.source_and_rights;
          checked(check.source_inspections?.length === 1 && ins?.inspected === true &&
            ins.usable === true && ins.real_camera === true && ins.third_party_rights_risk === false &&
            nonempty(ins.reviewer_ref) && nonempty(ins.observation) && ins.source_url === search.selected_url &&
            search.selected_url === check.selected_source_ref && rights?.source_url === search.selected_url &&
            ins.source_sha256 === search.source_sha256 && rights.source_sha256 === search.source_sha256,
            "Single licensed photograph requires inspection of the selected original");
        }
        checked(Array.isArray(check.candidate_refs) && new Set(check.candidate_refs.filter(nonempty)).size >= (single ? 1 : 2),
          "Preflight requires two distinct inspected source choices");
        checked(nonempty(check.selected_source_ref) && check.candidate_refs.includes(check.selected_source_ref),
          "Preflight requires a selected inspected source");
        checked(nonempty(check.feasible_plan) && check.completed_before_export === true,
          "Preflight must confirm a feasible plan before export");
        // Owner's temporary freeze: new interface recording/capture is prohibited.
        checked(check.new_interface_capture === false &&
          ["not_shown", "owner_provided_existing"].includes(check.interface_mode),
          "Owner temporarily prohibits any new interface capture");
        if (check.interface_mode === "not_shown") {
          checked(check.composition_mode === "brand_story_no_screen" && nonempty(check.brand_connection),
            "Screen-free content must have a concrete product-relevant story and brand connection");
        } else {
          checked(check.owner_existing_source_authorized === true && nonempty(check.product_source_ref) && validSha256(check.product_source_sha256),
            "Existing authentic product material requires explicit owner authorization and the inspected source hash");
          checked((kind === "image" ? ["integrated_scene", "native_screen"] : ["motivated_screen_cut", "tracked_screen"]).includes(check.composition_mode),
            "Ad preflight rejects floating display, split collage, and unrelated shots");
        }
      }
      if (key === "owner_benchmark" && check.status === "pass") {
        checked(check.reference_account === OWNER_BENCHMARK_ACCOUNT &&
          typeof check.reference_url === "string" && /^https:\/\/(www\.)?instagram\.com\/(p|reel|reels|tv)\/[A-Za-z0-9_-]+\/?(?:\?[^\s]*)?$/.test(check.reference_url) &&
          typeof check.reference_observed_on === "string" && /^\d{4}-\d{2}-\d{2}$/.test(check.reference_observed_on) && check.reference_inspected === true &&
          check.reviewed_sha256 === r.artifact_sha256 && check.mobile_comparison === true &&
          nonempty(check.composition_observation) && nonempty(check.typography_observation) && nonempty(check.originality_observation) &&
          (kind !== "video_review" || (check.reference_media_kind === "video" && nonempty(check.motion_observation))),
          "Owner benchmark requires an inspected specific @goodmorning_helen photo/video, actual file comparison, mobile hierarchy, and original material");
      }
      if (key === "owner_benchmark" && check.status === "pass") {
        checked(["original_media","visible_capture","verified_dated_measurement"].includes(check.reference_measurement_basis) &&
          validVisualMetrics(check.reference_metrics) && validVisualMetrics(check.export_metrics) && nonempty(check.adaptation_reason),
          "Benchmark must include concrete measured reference/export geometry and luminance, with reasoned adaptation");
        if (kind === "video_review") {
          checked(Array.isArray(check.reference_timed_observations) &&
            check.reference_timed_observations.length >= 2 &&
            new Set(check.reference_timed_observations.map(o=>o?.seconds)).size >= 2 &&
            check.reference_timed_observations.every(o => Number.isFinite(o?.seconds) && o.seconds >= 0 && nonempty(o.observation)),
            "Video benchmark requires at least two actually observed timestamped moments");
        }
      }
      if (key === "temporal_review" && check.status === "pass") {
        checked(check.reviewed_sha256 === r.artifact_sha256 && check.decoded_all_frames === true &&
          Number.isFinite(check.duration_seconds) && check.duration_seconds > 0 &&
          Number.isFinite(check.covered_from) && check.covered_from === 0 &&
          Number.isFinite(check.covered_to) && check.covered_to >= check.duration_seconds - 0.05 &&
          ["normal_playback", "ordered_frame_review"].includes(check.method),
          "Temporal review requires exact file, full decode and end-to-end coverage");
        if (check.method === "ordered_frame_review") {
          checked(Number.isFinite(check.max_sample_gap_seconds) && check.max_sample_gap_seconds > 0 && check.max_sample_gap_seconds <= 0.5 &&
            nonempty(check.critical_windows) && check.critical_frames_inspected === true,
            "Ordered review requires dense temporal sampling and critical transition frame inspection");
        }
      }
      if (key === "final_execution_review" && check.status === "pass") {
        checked(validSha256(r.artifact_sha256) && check.reviewed_sha256 === r.artifact_sha256,
          "Final execution review must identify the exact final artifact SHA-256");
        checked(["separate_agent", "human"].includes(check.reviewer_kind) && nonempty(check.reviewer_ref),
          "Final execution review requires a separate reviewer reference");
        checked(check.artifact_inspected === true && check.plan_compliance === true &&
          check.critical_defects === 0 && Array.isArray(check.issues) && check.issues.length === 0 &&
          typeof check.plan_deviation === "string" && !check.plan_deviation.trim() &&
          validSha256(check.plan_preview_sha256) &&
          check.plan_preview_sha256 === r.checks.production_preflight?.plan_preview?.plan_sha256,
          "Final execution review must confirm the approved plan, zero critical defects and the same plan proof");
        checked(!Object.hasOwn(check, "artistic_scores") && !Object.hasOwn(check, "design_verdict") &&
          !Object.hasOwn(check, "individual_observations"),
          "Final execution review must not perform a second subjective art review");
      }
      if (key === "independent_art_review" && check.status === "pass") {
        checked(validSha256(r.artifact_sha256) && check.reviewed_sha256 === r.artifact_sha256, "Independent art review must identify the exact artifact SHA-256");
        if (kind === "video_review") {
          checked(check.decision_stage === "plan" && validSha256(check.plan_preview_sha256) &&
            check.plan_preview_sha256 === r.checks.production_preflight?.plan_preview?.plan_sha256,
            "Video art decision must be made on the plan proof before assembly; the final file only confirms execution");
        }
        checked(["separate_agent", "human"].includes(check.reviewer_kind), "Independent art review requires a separate reviewer, not self-review");
        checked(nonempty(check.reviewer_ref), "Independent art review requires reviewer reference");
        validateArtScores(check, r, kind);
        if (REQUIRED_CHECKS[kind].every(k=>r.checks[k]?.status==="pass")) validateDesign(r,kind,check);
      }
      checked(check.repairable === undefined || (check.status === "fail" && typeof check.repairable === "boolean"), "repairable only applies to failures");
    }
    if(kind==="image" && report.imagegen_bridge_version===1){
      const source=r.checks.source_and_rights, pre=r.checks.production_preflight, search=r.checks.image_source_search;
      checked(search?.route==="imagegen" && search.search_rounds===3, "ImageGen bridge needs proven stock exhaustion");
      checked(source?.generated_by==="chatgpt_imagegen" && source.generated_original===true &&
        validSha256(source.source_sha256) && source.third_party_rights_risk===false && httpsRef(source.source_url) &&
        !source.license_url && source.source_url===pre?.selected_source_ref,
        "ImageGen must be identified as an original generated photo, not a licensed camera source");
      const inspected=pre?.source_inspections;
      checked(Array.isArray(inspected) && inspected.length===2 && new Set(inspected.map(x=>x.source_sha256)).size===2 &&
        inspected.every(x=>x.inspected===true && x.generated_source===true && x.real_camera===false && validSha256(x.source_sha256)
          && typeof x.photo_realism==="boolean" && nonempty(x.reviewer_ref) && nonempty(x.observation)) &&
        inspected.some(x=>x.source_url===source.source_url && x.source_sha256===source.source_sha256 && x.usable===true &&
          x.photo_realism===true && x.third_party_rights_risk===false),
        "Both ImageGen candidates require independent inspection and the chosen original must pass");
    }
    if(kind==='image' && (requirePhotoTypography || report.photo_typography_policy_version===1) && r.checks?.typography_mobile?.status==='pass')validatePhotoTypography(r);
    byId.set(r.id, r);
  }
  const stages = report.requested.map(({id,kind}) => {
    const r = byId.get(id);
    const attempts = r?.attempts ?? 0;
    const issues = REQUIRED_CHECKS[kind].flatMap(key => {
      const c = r?.checks[key];
      return c?.status === "pass" ? [] : [{check:key, status:c?.status ?? "unknown", evidence:c?.evidence ?? "No verified evidence", repairable:c?.repairable === true}];
    });
    if (mediaKinds.has(kind) && OWNER_REJECTED_SHA256.includes(r?.artifact_sha256)) {
      issues.push({check:"owner_decision",status:"fail",evidence:"Owner explicitly rejected this exact export",repairable:false});
    }
    const state = issues.length === 0 ? "accepted" : issues.some(i => i.status === "fail" && i.repairable) && attempts < 2 ? "revise" : "blocked";
    return {id,kind,state,attempts,issues};
  });
  // A draft cannot inherit an approval from another export or another order.
  for (const stage of stages) {
    if(stage.state!=="accepted" || !["video_handoff","publishing_draft"].includes(stage.kind))continue;
    const row=byId.get(stage.id);
    const media=stages.filter(s=>mediaKinds.has(s.kind));
    const accepted=media.filter(s=>s.state==="accepted");
    const hashes=accepted.map(s=>byId.get(s.id).artifact_sha256);
    let ok;
    if(stage.kind==="video_handoff"){
      ok=accepted.some(s=>s.kind==="video_review" && byId.get(s.id).artifact_sha256===row.artifact_sha256);
    }else{
      const pack=row.checks.exact_media_and_rights;
      const textReady=stages.some(s=>s.kind==="text"&&s.state==="accepted");
      ok=textReady && (media.length===0 ?
        pack.text_only===true && !row.artifact_sha256 && !pack.artifact_sha256s?.length :
        !pack.text_only && accepted.length===media.length && new Set(hashes).size===hashes.length &&
        JSON.stringify(pack.artifact_sha256s)===JSON.stringify(hashes) &&
        (!row.artifact_sha256 || (hashes.length===1 && hashes[0]===row.artifact_sha256)));
      if(ok && (pack.format==="carousel" || (media.length>1 && media.every(s=>s.kind==="image")))){
        const series=pack.series_review;
        ok=hashes.length>=2 && media.every(s=>s.kind==="image") &&
          series?.verdict==="pass" && series.standard_sha256===DESIGN_HASH &&
          ["human","separate_agent"].includes(series.reviewer_kind) && nonempty(series.reviewer_ref) &&
          concreteObservation(series.observation) && JSON.stringify(series.order)===JSON.stringify(hashes);
      }
    }
    if(!ok){
      stage.state="blocked";
      stage.issues.push({check:"media_design",status:"fail",evidence:"MDS 3.0: missing exact accepted media or series order",repairable:false});
    }
  }
  const count = stages.filter(s => s.state === "accepted").length;
  const status = count === stages.length ? "ready" : count > 0 ? "partial" : stages.some(s => s.state === "revise") ? "revise" : "blocked";
  return {status, accepted:count, total:stages.length, stages, delivery:"not_assessed", public_publication:"not_assessed"};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    if (process.argv[2] === "--authorize-imagegen") {
      checked(process.argv.length === 4, "Usage: node agent/quality-gate.mjs --authorize-imagegen source-search.json");
      validateImageSearch(JSON.parse(readFileSync(process.argv[3], "utf8")), true);
      console.log("IMAGEGEN_SOURCE_SEARCH_PASS");
    } else {
    checked(process.argv.length === 3, "Usage: node agent/quality-gate.mjs report.json");
    const result = assess(JSON.parse(readFileSync(process.argv[2], "utf8")));
    console.log(JSON.stringify(result, null, 2));
    process.exitCode = result.status === "ready" ? 0 : 2;
    }
  } catch (e) {
    console.error("Quality report invalid: " + e.message);
    process.exitCode = 1;
  }
}

