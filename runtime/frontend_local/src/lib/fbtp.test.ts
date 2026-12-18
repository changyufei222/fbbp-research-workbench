import assert from "node:assert/strict";
import test from "node:test";

const { buildFormalRunSummary, parseFormalCaseConfig } = await import(
  new URL("./fbtp.ts", import.meta.url).href
);

void test("parseFormalCaseConfig extracts top-level case metadata", () => {
  const parsed = parseFormalCaseConfig(
    [
      "case_id: covunibind_binding_review_01",
      "title: CoVUniBind binding evidence review for target set A",
      "task_type: evidence_review",
      "runtime_profile: local_formal",
      'mcp_contract_version: "1.0"',
      "dataset_version: covunibind_v2026_04",
      "prompt_file: examples/prompts/covunibind_structured_rbd.txt",
      "inputs:",
      "  target: SARS-CoV-2 RBD",
    ].join("\n")
  );

  assert.deepEqual(parsed, {
    caseId: "covunibind_binding_review_01",
    title: "CoVUniBind binding evidence review for target set A",
    taskType: "evidence_review",
    runtimeProfile: "local_formal",
    datasetVersion: "covunibind_v2026_04",
    promptFile: "examples/prompts/covunibind_structured_rbd.txt",
  });
});

void test("buildFormalRunSummary exposes artifact links and conclusion preview", () => {
  const summary = buildFormalRunSummary({
    projectRoot: "<local_path_removed>",
    runDir:
      "<local_path_removed>\\deerflow-fbtp-research-agent\\runs\\20260415_203109_covunibind_binding_review_01",
    manifest: {
      run_id: "20260415_203109_covunibind_binding_review_01",
      case_id: "covunibind_binding_review_01",
      status: "succeeded",
      completed_at_utc: "2026-04-15T12:31:09Z",
    },
    report: {
      completion_mode: "full",
      termination_reason: null,
      conclusions: ["Antibody 35b5 is strongly supported for RBD binding."],
    },
  });

  assert.equal(summary.runId, "20260415_203109_covunibind_binding_review_01");
  assert.equal(summary.caseId, "covunibind_binding_review_01");
  assert.equal(summary.status, "succeeded");
  assert.equal(summary.completionMode, "full");
  assert.equal(summary.conclusionPreview, "Antibody 35b5 is strongly supported for RBD binding.");
  assert.equal(summary.files[0]?.href, "/api/fbtp/file?path=deerflow-fbtp-research-agent%2Fruns%2F20260415_203109_covunibind_binding_review_01%2Freport.md");
});
