import { promises as fs } from "fs";
import path from "path";
import { promisify } from "util";
import { execFile } from "child_process";

const execFileAsync = promisify(execFile);

export type DemoName = "ragppi" | "covunibind";

export type DemoResult = {
  thread_id: string;
  prompt: string;
  available_tools: string[];
  answer: string;
  tool_events: Array<{
    name?: string | null;
    tool_call_id?: string | null;
    content?: string | null;
  }>;
};

export type EvalSummary = {
  samples?: number;
  answer_rate?: number;
  error_rate?: number;
  avg_context_count?: number;
  avg_top_score?: number;
  avg_latency_ms?: number;
  avg_gt_char_f1?: number;
  avg_answer_keyword_hit_rate?: number;
  avg_source_hit_rate?: number;
  routes?: Record<string, number>;
};

export type ArtifactFile = {
  label: string;
  relativePath: string;
  href: string;
  kind: "report" | "artifact" | "screenshot" | "snapshot" | "log";
};

export type AskRagResponse = {
  query: string;
  record_type?: string | null;
  filters: string[];
  top_k: number;
  answer: string | null;
  result_count: number;
  results: Array<{
    source?: string | null;
    chunk_id?: string | null;
    score?: number | null;
    excerpt?: string | null;
    metadata?: Record<string, unknown>;
  }>;
};

export type DashboardResponse = {
  projectRoot: string;
  workspaceRoot: string;
  ragppiDemo: DemoResult | null;
  covDemo: DemoResult | null;
  ragppiMarkdown: string | null;
  covMarkdown: string | null;
  ragppiEval: EvalSummary | null;
  reportFiles: ArtifactFile[];
  latestArtifactLabel: string | null;
  latestArtifactFiles: ArtifactFile[];
  latestScreenshotFiles: ArtifactFile[];
  formalCases: FormalCaseSummary[];
};

export type FormalRunSummary = {
  runId: string;
  caseId: string;
  status: string;
  completionMode: string | null;
  terminationReason: string | null;
  completedAtUtc: string | null;
  conclusionPreview: string | null;
  files: ArtifactFile[];
};

export type FormalCaseSummary = {
  caseId: string;
  title: string;
  taskType: string;
  runtimeProfile: string;
  datasetVersion: string;
  promptFile: string;
  manualCommand: string;
  latestRun: FormalRunSummary | null;
};

function getProjectRoot(): string {
  return process.env.FBTP_PROJECT_ROOT || "<local_path_removed>";
}

function getWorkspaceRoot(): string {
  return path.join(getProjectRoot(), "deerflow-fbtp-research-agent");
}

function getReportsRoot(): string {
  return path.join(getWorkspaceRoot(), "reports");
}

function getArtifactsRoot(): string {
  return path.join(getWorkspaceRoot(), "artifacts");
}

function getFormalCaseConfigsRoot(): string {
  return path.join(getWorkspaceRoot(), "configs", "formal_cases");
}

function getFormalRunsRoot(): string {
  return path.join(getWorkspaceRoot(), "runs");
}

function getRagkbRoot(): string {
  return path.join(getProjectRoot(), "llm-rag-knowledge-base");
}

function getDemoPaths(name: DemoName) {
  const reports = getReportsRoot();
  return {
    json: path.join(reports, `${name}_demo.json`),
    md: path.join(reports, `${name}_demo.md`),
  };
}

function toRelativeProjectPathFrom(projectRoot: string, absPath: string): string {
  return path.relative(projectRoot, absPath).replaceAll("\\", "/");
}

function toRelativeProjectPath(absPath: string): string {
  return toRelativeProjectPathFrom(getProjectRoot(), absPath);
}

function toFileHref(relativePath: string): string {
  return `/api/fbtp/file?path=${encodeURIComponent(relativePath)}`;
}

function toArtifactFile(absPath: string, label: string, kind: ArtifactFile["kind"]): ArtifactFile {
  const relativePath = toRelativeProjectPath(absPath);
  return {
    label,
    relativePath,
    href: toFileHref(relativePath),
    kind,
  };
}

function stripWrappedYamlString(value: string): string {
  const trimmed = value.trim();
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

export function parseFormalCaseConfig(content: string): Omit<FormalCaseSummary, "latestRun" | "manualCommand"> {
  const fields: Record<string, string> = {};
  for (const rawLine of content.split(/\r?\n/)) {
    if (!rawLine || /^\s/.test(rawLine) || rawLine.trimStart().startsWith("#")) {
      continue;
    }
    const match = rawLine.match(/^([A-Za-z0-9_]+):\s*(.*)$/);
    if (!match) {
      continue;
    }
    const key = match[1];
    if (!key) {
      continue;
    }
    fields[key] = stripWrappedYamlString(match[2] ?? "");
  }

  return {
    caseId: fields.case_id ?? "",
    title: fields.title ?? fields.case_id ?? "",
    taskType: fields.task_type ?? "",
    runtimeProfile: fields.runtime_profile ?? "",
    datasetVersion: fields.dataset_version ?? "",
    promptFile: fields.prompt_file ?? "",
  };
}

type FormalRunSummaryInput = {
  projectRoot: string;
  runDir: string;
  manifest: {
    run_id: string;
    case_id: string;
    status: string;
    completed_at_utc?: string | null;
  };
  report?: {
    completion_mode?: string | null;
    termination_reason?: string | null;
    conclusions?: string[] | null;
  } | null;
};

function buildFormalRunFiles(projectRoot: string, runDir: string, hasReport: boolean): ArtifactFile[] {
  const specs: Array<{ name: string; label: string; kind: ArtifactFile["kind"] }> = hasReport
    ? [
        { name: "report.md", label: "report.md", kind: "report" },
        { name: "report.json", label: "report.json", kind: "report" },
        { name: "evidence.json", label: "evidence.json", kind: "artifact" },
        { name: "tool_calls.jsonl", label: "tool_calls.jsonl", kind: "log" },
        { name: "run_manifest.json", label: "run_manifest.json", kind: "artifact" },
      ]
    : [{ name: "run_manifest.json", label: "run_manifest.json", kind: "artifact" }];

  return specs.map(({ name, label, kind }) => {
    const absPath = path.join(runDir, name);
    const relativePath = toRelativeProjectPathFrom(projectRoot, absPath);
    return {
      label,
      relativePath,
      href: toFileHref(relativePath),
      kind,
    };
  });
}

export function buildFormalRunSummary({
  projectRoot,
  runDir,
  manifest,
  report,
}: FormalRunSummaryInput): FormalRunSummary {
  const conclusionPreview = report?.conclusions?.[0] ?? null;

  return {
    runId: manifest.run_id,
    caseId: manifest.case_id,
    status: manifest.status,
    completionMode: report?.completion_mode ?? null,
    terminationReason: report?.termination_reason ?? null,
    completedAtUtc: manifest.completed_at_utc ?? null,
    conclusionPreview,
    files: buildFormalRunFiles(projectRoot, runDir, Boolean(report)),
  };
}

async function readJsonIfExists<T>(filePath: string): Promise<T | null> {
  try {
    const text = await fs.readFile(filePath, "utf-8");
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

async function readTextIfExists(filePath: string): Promise<string | null> {
  try {
    return await fs.readFile(filePath, "utf-8");
  } catch {
    return null;
  }
}

async function listFilesIfExists(dirPath: string): Promise<string[]> {
  try {
    const entries = await fs.readdir(dirPath, { withFileTypes: true });
    return entries.filter((entry) => entry.isFile()).map((entry) => path.join(dirPath, entry.name));
  } catch {
    return [];
  }
}

async function findLatestArtifactDirectory(): Promise<{ label: string; path: string } | null> {
  try {
    const entries = await fs.readdir(getArtifactsRoot(), { withFileTypes: true });
    const dirs = await Promise.all(
      entries
        .filter((entry) => entry.isDirectory())
        .map(async (entry) => {
          const fullPath = path.join(getArtifactsRoot(), entry.name);
          const stat = await fs.stat(fullPath);
          return { label: entry.name, path: fullPath, mtimeMs: stat.mtimeMs };
        })
    );

    dirs.sort((a, b) => b.mtimeMs - a.mtimeMs);
    return dirs[0] ?? null;
  } catch {
    return null;
  }
}

async function readFormalRunSummary(runDir: string): Promise<FormalRunSummary | null> {
  const [manifest, report] = await Promise.all([
    readJsonIfExists<FormalRunSummaryInput["manifest"]>(path.join(runDir, "run_manifest.json")),
    readJsonIfExists<FormalRunSummaryInput["report"]>(path.join(runDir, "report.json")),
  ]);

  if (!manifest) {
    return null;
  }

  return buildFormalRunSummary({
    projectRoot: getProjectRoot(),
    runDir,
    manifest,
    report,
  });
}

async function findLatestFormalRun(caseId: string): Promise<FormalRunSummary | null> {
  try {
    const entries = await fs.readdir(getFormalRunsRoot(), { withFileTypes: true });
    const runDirs = entries
      .filter((entry) => entry.isDirectory() && entry.name.endsWith(`_${caseId}`))
      .map((entry) => path.join(getFormalRunsRoot(), entry.name))
      .sort((left, right) => right.localeCompare(left));

    for (const runDir of runDirs) {
      const summary = await readFormalRunSummary(runDir);
      if (summary) {
        return summary;
      }
    }
    return null;
  } catch {
    return null;
  }
}

async function listFormalCases(): Promise<FormalCaseSummary[]> {
  try {
    const entries = await fs.readdir(getFormalCaseConfigsRoot(), { withFileTypes: true });
    const caseFiles = entries
      .filter((entry) => entry.isFile() && /\.(ya?ml)$/i.test(entry.name))
      .map((entry) => path.join(getFormalCaseConfigsRoot(), entry.name))
      .sort();

    return await Promise.all(
      caseFiles.map(async (caseFile) => {
        const parsed = parseFormalCaseConfig(await fs.readFile(caseFile, "utf-8"));
        return {
          ...parsed,
          manualCommand: `powershell -ExecutionPolicy Bypass -File .\\deerflow-fbtp-research-agent\\scripts\\run_formal_case.ps1 -CaseId ${parsed.caseId}`,
          latestRun: await findLatestFormalRun(parsed.caseId),
        };
      })
    );
  } catch {
    return [];
  }
}

export async function getDashboardData(): Promise<DashboardResponse> {
  const ragppiPaths = getDemoPaths("ragppi");
  const covPaths = getDemoPaths("covunibind");
  const evalSummaryPath = path.join(getRagkbRoot(), "reports", "ragppi_sample", "offline_eval_summary.json");

  const [ragppiDemo, covDemo, ragppiMarkdown, covMarkdown, ragppiEval, reportPaths, latestArtifact, formalCases] = await Promise.all([
    readJsonIfExists<DemoResult>(ragppiPaths.json),
    readJsonIfExists<DemoResult>(covPaths.json),
    readTextIfExists(ragppiPaths.md),
    readTextIfExists(covPaths.md),
    readJsonIfExists<EvalSummary>(evalSummaryPath),
    listFilesIfExists(getReportsRoot()),
    findLatestArtifactDirectory(),
    listFormalCases(),
  ]);

  const reportFiles = reportPaths
    .filter((filePath) => /\.(json|md)$/i.test(filePath))
    .sort()
    .map((filePath) => toArtifactFile(filePath, path.basename(filePath), "report"));

  let latestArtifactFiles: ArtifactFile[] = [];
  let latestScreenshotFiles: ArtifactFile[] = [];
  if (latestArtifact) {
    const [artifactRootFiles, screenshotFiles, snapshotFiles, logFiles] = await Promise.all([
      listFilesIfExists(latestArtifact.path),
      listFilesIfExists(path.join(latestArtifact.path, "screenshots")),
      listFilesIfExists(path.join(latestArtifact.path, "snapshots")),
      listFilesIfExists(path.join(latestArtifact.path, "logs")),
    ]);

    latestArtifactFiles = [
      ...artifactRootFiles.map((filePath) => toArtifactFile(filePath, path.basename(filePath), "artifact")),
      ...snapshotFiles.map((filePath) => toArtifactFile(filePath, `snapshot/${path.basename(filePath)}`, "snapshot")),
      ...logFiles.map((filePath) => toArtifactFile(filePath, `log/${path.basename(filePath)}`, "log")),
    ];

    latestScreenshotFiles = screenshotFiles.map((filePath) =>
      toArtifactFile(filePath, path.basename(filePath), "screenshot")
    );
  }

  return {
    projectRoot: getProjectRoot(),
    workspaceRoot: getWorkspaceRoot(),
    ragppiDemo,
    covDemo,
    ragppiMarkdown,
    covMarkdown,
    ragppiEval,
    reportFiles,
    latestArtifactLabel: latestArtifact?.label ?? null,
    latestArtifactFiles,
    latestScreenshotFiles,
    formalCases,
  };
}

export async function runDemoScript(name: DemoName) {
  const scriptName = name === "ragppi" ? "run_deerflow_ragppi_demo.ps1" : "run_deerflow_covunibind_demo.ps1";
  const scriptPath = path.join(getWorkspaceRoot(), "scripts", scriptName);

  if (!process.env.OPENAI_API_KEY) {
    throw new Error("OPENAI_API_KEY is not set for the frontend process.");
  }

  const { stdout, stderr } = await execFileAsync(
    "powershell.exe",
    ["-ExecutionPolicy", "Bypass", "-File", scriptPath],
    {
      cwd: getProjectRoot(),
      env: {
        ...process.env,
        OPENAI_API_KEY: process.env.OPENAI_API_KEY,
      },
      timeout: 1000 * 60 * 25,
      maxBuffer: 1024 * 1024 * 20,
    }
  );

  return {
    name,
    stdout,
    stderr,
    ...(await getDashboardData()),
  };
}

export async function runFormalCase(caseId: string) {
  if (!/^[A-Za-z0-9_]+$/.test(caseId)) {
    throw new Error("Invalid formal case id.");
  }

  const scriptPath = path.join(getWorkspaceRoot(), "scripts", "run_formal_case.ps1");

  if (!process.env.OPENAI_API_KEY) {
    throw new Error("OPENAI_API_KEY is not set for the frontend process.");
  }

  const { stdout, stderr } = await execFileAsync(
    "powershell.exe",
    ["-ExecutionPolicy", "Bypass", "-File", scriptPath, "-CaseId", caseId],
    {
      cwd: getProjectRoot(),
      env: {
        ...process.env,
        OPENAI_API_KEY: process.env.OPENAI_API_KEY,
      },
      timeout: 1000 * 60 * 25,
      maxBuffer: 1024 * 1024 * 20,
    }
  );

  return {
    caseId,
    stdout,
    stderr,
    ...(await getDashboardData()),
  };
}

async function getWslIp(): Promise<string> {
  const { stdout } = await execFileAsync("wsl", ["hostname", "-I"], {
    cwd: getProjectRoot(),
    timeout: 1000 * 20,
  });
  const raw = stdout.trim();
  if (!raw) {
    throw new Error("Could not determine WSL IP.");
  }
  return raw.split(/\s+/)[0] ?? raw;
}

function getRagPython(): string {
  return path.join(getProjectRoot(), "fbtp-mcp-rag-server", ".venv", "Scripts", "python.exe");
}

export async function askRagQuestion(input: {
  query: string;
  dataset: "all" | "ragppi" | "covunibind";
  filters?: string[];
  topK?: number;
  includeEvidence?: boolean;
  answerMode?: string;
  minScore?: number;
}) {
  const wslIp = await getWslIp();
  const scriptPath = path.join(getWorkspaceRoot(), "scripts", "query_private_rag.py");
  const args = [
    scriptPath,
    "--query",
    input.query,
    "--dataset",
    input.dataset,
    "--top-k",
    String(input.topK ?? 5),
    "--record-type",
    "csv",
    "--answer-mode",
    input.answerMode ?? "extractive",
    "--min-score",
    String(input.minScore ?? 0),
  ];

  for (const filter of input.filters ?? []) {
    if (filter.trim()) {
      args.push("--filter", filter.trim());
    }
  }

  if (input.includeEvidence) {
    args.push("--include-evidence");
  }

  const { stdout } = await execFileAsync(getRagPython(), args, {
    cwd: getProjectRoot(),
    timeout: 1000 * 60 * 5,
    maxBuffer: 1024 * 1024 * 10,
    env: {
      ...process.env,
      FBTP_PROJECT_ROOT: getProjectRoot(),
      PGHOST: wslIp,
      PGPORT: "5432",
      PGDATABASE: "ragkb",
      PGUSER: "ragkb",
      PGPASSWORD: "ragkb",
      PGTABLE: "rag_documents",
      PGCONNECT_TIMEOUT: "5",
      EMBEDDING_PROVIDER: process.env.EMBEDDING_PROVIDER || "local_hash",
      ANSWER_MODE: process.env.ANSWER_MODE || "extractive",
      PYTHONIOENCODING: "utf-8",
    },
  });

  return JSON.parse(stdout) as AskRagResponse;
}

export function resolveSafeProjectPath(relativePath: string): string {
  const projectRoot = getProjectRoot();
  const normalized = path.normalize(relativePath).replace(/^([/\\])+/, "");
  const absPath = path.resolve(projectRoot, normalized);

  const allowedRoots = [getWorkspaceRoot(), getRagkbRoot()];
  if (!allowedRoots.some((root) => absPath.startsWith(root))) {
    throw new Error("Path is outside allowed roots.");
  }

  return absPath;
}
