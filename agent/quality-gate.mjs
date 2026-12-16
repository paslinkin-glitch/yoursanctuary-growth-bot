import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

// Structural acceptance gate. Actual evidence must be inspected by the agent.
export const REQUIRED_CHECKS = Object.freeze({
  text: ["intent_and_brand", "facts_and_originality", "language_and_format"],
  image: ["actual_file_and_dimensions", "source_and_rights", "visual_quality", "brand_and_readability", "typography_mobile", "reference_calibration", "art_direction_and_compositing", "independent_art_review", "delivery_link"],
  video_brief: ["intent_and_concept", "shot_plan_and_brand", "reference_calibration", "source_and_approval_conditions"],
  video_review: ["exact_file_and_full_review", "technical_format_and_audio", "dramaturgy_and_editing", "color_and_realism", "brand_and_readability", "typography_mobile", "reference_calibration", "screen_continuity_and_compositing", "independent_art_review", "rights_and_sources"],
  video_handoff: ["exact_file_and_version", "access_and_private_link"],
  analytics: ["source_and_period", "calculation_and_denominator", "limitations_and_next_action"],
  publishing_draft: ["exact_media_and_rights", "channel_and_caption", "private_draft_package"],
  publication_connectivity: ["read_only_check", "current_account_identity", "current_verified_status"],
  other: ["intent", "actual_result", "limitations_and_delivery"]
});
const validSha256 = (s) => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const nonempty = (s) => typeof s === "string" && s.trim().length > 0;
function checked(condition, message) { if (!condition) throw new Error(message); }

export function assess(report) {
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
    checked(Number.isInteger(r.attempts) && r.attempts >= 0 && r.attempts <= 2, "attempts must be 0–2");
    checked(r.checks && typeof r.checks === "object" && !Array.isArray(r.checks), "checks must be an object");
    for (const [key, check] of Object.entries(r.checks)) {
      checked(REQUIRED_CHECKS[expected.get(r.id)].includes(key), "unexpected check: " + key);
      checked(check && ["pass", "fail", "unknown"].includes(check.status) && nonempty(check.evidence), "check must have explicit status and evidence/reason: " + key);
      if (key === "independent_art_review" && check.status === "pass") {
        checked(validSha256(r.artifact_sha256) && check.reviewed_sha256 === r.artifact_sha256, "Independent art review must identify the exact artifact SHA-256");
        checked(["separate_agent", "human"].includes(check.reviewer_kind), "Independent art review requires a separate reviewer, not self-review");
        checked(nonempty(check.reviewer_ref), "Independent art review requires a reviewer reference");
      }
      checked(check.repairable === undefined || (check.status === "fail" && typeof check.repairable === "boolean"), "repairable only applies to failures");
    }
    byId.set(r.id, r);
  }
  const stages = report.requested.map(({id,kind}) => {
    const r = byId.get(id);
    const attempts = r?.attempts ?? 0;
    const issues = REQUIRED_CHECKS[kind].flatMap(key => {
      const c = r?.checks[key];
      return c?.status === "pass" ? [] : [{check:key, status:c?.status ?? "unknown", evidence:c?.evidence ?? "No verified evidence", repairable:c?.repairable === true}];
    });
    const state = issues.length === 0 ? "accepted" : issues.some(i => i.status === "fail" && i.repairable) && attempts < 2 ? "revise" : "blocked";
    return {id,kind,state,attempts,issues};
  });
  const count = stages.filter(s => s.state === "accepted").length;
  const status = count === stages.length ? "ready" : count > 0 ? "partial" : stages.some(s => s.state === "revise") ? "revise" : "blocked";
  return {status, accepted:count, total:stages.length, stages, delivery:"not_assessed", public_publication:"not_assessed"};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    checked(process.argv.length === 3, "Usage: node agent/quality-gate.mjs report.json");
    const result = assess(JSON.parse(readFileSync(process.argv[2], "utf8")));
    console.log(JSON.stringify(result, null, 2));
    process.exitCode = result.status === "ready" ? 0 : 2;
  } catch (e) {
    console.error("Quality report invalid: " + e.message);
    process.exitCode = 1;
  }
}
