"use client";

import { useEffect, useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type DemoResult = {
  thread_id: string;
  prompt: string;
  available_tools: string[];
  answer: string;
  tool_events: Array<{ name?: string | null; tool_call_id?: string | null; content?: string | null }>;
};

type EvalSummary = {
  samples?: number;
  answer_rate?: number;
  error_rate?: number;
  avg_context_count?: number;
  avg_top_score?: number;
  avg_latency_ms?: number;
  avg_gt_char_f1?: number;
  avg_answer_keyword_hit_rate?: number;
  avg_source_hit_rate?: number;
};

type ArtifactFile = {
  label: string;
  relativePath: string;
  href: string;
  kind: "report" | "artifact" | "screenshot" | "snapshot" | "log";
};

type DashboardResponse = {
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

type FormalRunSummary = {
  runId: string;
  caseId: string;
  status: string;
  completionMode: string | null;
  terminationReason: string | null;
  completedAtUtc: string | null;
  conclusionPreview: string | null;
  files: ArtifactFile[];
};

type FormalCaseSummary = {
  caseId: string;
  title: string;
  taskType: string;
  runtimeProfile: string;
  datasetVersion: string;
  promptFile: string;
  manualCommand: string;
  latestRun: FormalRunSummary | null;
};

type AskRagResponse = {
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

function SectionTitle({ title, description }: { title: string; description?: string }) {
  return (
    <div className="mb-4 space-y-1">
      <h2 className="text-2xl font-semibold tracking-tight text-zinc-950">{title}</h2>
      {description ? <p className="max-w-3xl text-sm leading-6 text-zinc-600">{description}</p> : null}
    </div>
  );
}

function MetricCard({ label, value }: { label: string; value: string }) {
  return (
    <Card className="border-zinc-200 bg-white shadow-sm">
      <CardHeader className="pb-2">
        <CardDescription className="text-zinc-500">{label}</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-semibold tracking-tight text-zinc-950">{value}</div>
      </CardContent>
    </Card>
  );
}

function ToolTrace({ demo }: { demo: DemoResult | null }) {
  if (!demo?.tool_events?.length) {
    return <div className="text-sm text-zinc-500">No tool events yet.</div>;
  }

  return (
    <div className="space-y-3">
      {demo.tool_events.slice(0, 8).map((event, index) => (
        <Card key={`${event.name}-${index}`} className="border-zinc-200 bg-white shadow-sm">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-zinc-950">{event.name || `Tool ${index + 1}`}</CardTitle>
            <CardDescription className="text-zinc-500">{event.tool_call_id || "no tool_call_id"}</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-200 bg-zinc-950 p-3 text-xs text-zinc-50">
              {event.content || "(empty)"}
            </pre>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function ArtifactLinkGrid({ files }: { files: ArtifactFile[] }) {
  if (!files.length) {
    return <div className="text-sm text-zinc-500">No artifact files available yet.</div>;
  }

  return (
    <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
      {files.map((file) => (
        <a
          key={file.relativePath}
          href={file.href}
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-zinc-200 bg-white p-4 shadow-sm transition hover:border-cyan-300 hover:bg-cyan-50/40"
        >
          <div className="text-sm font-medium text-zinc-950">{file.label}</div>
          <div className="mt-1 text-xs uppercase tracking-wide text-cyan-700">{file.kind}</div>
          <div className="mt-2 break-all text-xs text-zinc-500">{file.relativePath}</div>
        </a>
      ))}
    </div>
  );
}

function ScreenshotGallery({ files }: { files: ArtifactFile[] }) {
  if (!files.length) {
    return <div className="text-sm text-zinc-500">No screenshots captured yet.</div>;
  }

  return (
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
      {files.map((file) => (
        <a key={file.relativePath} href={file.href} target="_blank" rel="noreferrer" className="group space-y-2">
          <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white shadow-sm">
            <img src={file.href} alt={file.label} className="h-48 w-full object-cover transition duration-300 group-hover:scale-[1.02]" />
          </div>
          <div className="text-sm text-zinc-700">{file.label}</div>
        </a>
      ))}
    </div>
  );
}

function DemoAnswerCard({ title, description, content }: { title: string; description: string; content: string | null | undefined }) {
  return (
    <Card className="border-zinc-200 bg-white shadow-sm">
      <CardHeader>
        <CardTitle className="text-zinc-950">{title}</CardTitle>
        <CardDescription className="text-zinc-500">{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <pre className="max-h-[34rem] overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-200 bg-zinc-950 p-4 text-sm text-zinc-50">
          {content || "No result yet."}
        </pre>
      </CardContent>
    </Card>
  );
}

function findRunFile(run: FormalRunSummary | null | undefined, fileName: string) {
  return run?.files.find((file) => file.relativePath.endsWith(`/${fileName}`));
}

function RunStatusBadge({ run }: { run: FormalRunSummary | null }) {
  if (!run) {
    return <Badge variant="outline">No run yet</Badge>;
  }

  const variant =
    run.status === "succeeded"
      ? run.completionMode === "full"
        ? "default"
        : "secondary"
      : run.status === "failed"
        ? "destructive"
        : "outline";

  return (
    <Badge variant={variant}>
      {run.status}
      {run.completionMode ? ` · ${run.completionMode}` : ""}
    </Badge>
  );
}

export function FbtpShowcase() {
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [running, setRunning] = useState<"ragppi" | "covunibind" | null>(null);
  const [runningFormalCase, setRunningFormalCase] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("What is reported about the interaction between KLK7 and CDSN?");
  const [dataset, setDataset] = useState<"all" | "ragppi" | "covunibind">("ragppi");
  const [filtersText, setFiltersText] = useState("");
  const [topK, setTopK] = useState("5");
  const [askLoading, setAskLoading] = useState(false);
  const [askResult, setAskResult] = useState<AskRagResponse | null>(null);

  async function load() {
    setError(null);
    const res = await fetch("/api/fbtp/dashboard", { cache: "no-store" });
    if (!res.ok) throw new Error(`Failed to load dashboard: ${res.status}`);
    setData((await res.json()) as DashboardResponse);
  }

  useEffect(() => {
    load().catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  async function runDemo(name: "ragppi" | "covunibind") {
    setRunning(name);
    setError(null);
    try {
      const res = await fetch("/api/fbtp/run-demo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ demo: name }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || `Failed to run ${name}`);
      setData((prev) => ({ ...(prev || {}), ...json } as DashboardResponse));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(null);
    }
  }

  async function runFormal(caseId: string) {
    setRunningFormalCase(caseId);
    setError(null);
    try {
      const res = await fetch("/api/fbtp/run-formal-case", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ caseId }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.error || `Failed to run ${caseId}`);
      setData((prev) => ({ ...(prev || {}), ...json } as DashboardResponse));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunningFormalCase(null);
    }
  }

  async function askRag() {
    setAskLoading(true);
    setError(null);
    try {
      const filters = filtersText
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);

      const res = await fetch("/api/fbtp/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          dataset,
          filters,
          topK: Number(topK || 5),
          includeEvidence: true,
          answerMode: "extractive",
        }),
      });
      const json = (await res.json()) as AskRagResponse & { error?: string };
      if (!res.ok) {
        throw new Error(json.error || "Ask RAG failed");
      }
      setAskResult(json);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setAskLoading(false);
    }
  }

  const metrics = useMemo(() => {
    const summary = data?.ragppiEval;
    if (!summary) return [];
    return [
      { label: "RAGPPI Samples", value: String(summary.samples ?? "—") },
      { label: "Answer Rate", value: summary.answer_rate != null ? `${(summary.answer_rate * 100).toFixed(1)}%` : "—" },
      { label: "Avg Latency", value: summary.avg_latency_ms != null ? `${summary.avg_latency_ms.toFixed(1)} ms` : "—" },
      { label: "Char F1", value: summary.avg_gt_char_f1 != null ? summary.avg_gt_char_f1.toFixed(3) : "—" },
      { label: "Keyword Hit", value: summary.avg_answer_keyword_hit_rate != null ? `${(summary.avg_answer_keyword_hit_rate * 100).toFixed(1)}%` : "—" },
      { label: "Source Hit", value: summary.avg_source_hit_rate != null ? `${(summary.avg_source_hit_rate * 100).toFixed(1)}%` : "—" },
    ];
  }, [data]);

  return (
    <div className="min-h-screen bg-zinc-50 text-zinc-900">
      <div className="mx-auto max-w-7xl space-y-12 px-6 py-10">
        <section className="overflow-hidden rounded-3xl border border-zinc-200 bg-white shadow-sm">
          <div className="bg-gradient-to-r from-cyan-600 via-sky-600 to-indigo-600 px-8 py-10 text-white">
            <div className="max-w-4xl space-y-4">
              <div className="inline-flex rounded-full bg-white/15 px-3 py-1 text-xs font-medium text-cyan-50">
                FBTP Portfolio · Showcase + Interactive Demos
              </div>
              <h1 className="text-4xl font-semibold tracking-tight md:text-5xl">FBTP Agent / RAG / MCP 展示页</h1>
              <p className="max-w-3xl text-sm leading-7 text-cyan-50/90 md:text-base">
                这里集中展示你已经跑通的成果：公开蛋白数据集、私有 MCP 知识检索、DeerFlow 工具调用、离线评测结果，以及可以手动提问的本地 RAG demo。
              </p>
              <div className="flex flex-wrap gap-3 pt-2">
                <Button variant="secondary" onClick={() => runDemo("ragppi")} disabled={running !== null}>
                  {running === "ragppi" ? "Running RAGPPI..." : "Run RAGPPI Demo"}
                </Button>
                <Button variant="secondary" onClick={() => runDemo("covunibind")} disabled={running !== null}>
                  {running === "covunibind" ? "Running CoVUniBind..." : "Run CoVUniBind Demo"}
                </Button>
                <Button variant="outline" className="border-white/40 bg-transparent text-white hover:bg-white/10" onClick={() => load().catch((e) => setError(String(e)))} disabled={running !== null}>
                  Refresh Results
                </Button>
              </div>
            </div>
          </div>
          <div className="grid gap-4 px-8 py-6 sm:grid-cols-2 xl:grid-cols-3">
            {metrics.map((metric) => (
              <MetricCard key={metric.label} label={metric.label} value={metric.value} />
            ))}
          </div>
        </section>

        {error ? <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div> : null}

        <section>
          <SectionTitle
            title="Formal Case Runner"
            description="这里是正式 contract 的入口，不是旧 demo wrapper。每个 case 都会直接产出 runs/ 下的 report、evidence、tool trace 和 manifest。"
          />
          <div className="grid gap-6 xl:grid-cols-2">
            {!(data?.formalCases || []).length ? (
              <div className="rounded-2xl border border-dashed border-zinc-300 bg-white/70 p-6 text-sm text-zinc-500">
                No formal cases discovered yet.
              </div>
            ) : null}
            {(data?.formalCases || []).map((formalCase) => {
              const reportFile = findRunFile(formalCase.latestRun, "report.md");
              const evidenceFile = findRunFile(formalCase.latestRun, "evidence.json");
              const traceFile = findRunFile(formalCase.latestRun, "tool_calls.jsonl");

              return (
                <Card key={formalCase.caseId} className="border-zinc-200 bg-white shadow-sm">
                  <CardHeader className="space-y-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-2">
                        <CardTitle className="text-zinc-950">{formalCase.title}</CardTitle>
                        <CardDescription className="text-zinc-500">{formalCase.caseId}</CardDescription>
                      </div>
                      <RunStatusBadge run={formalCase.latestRun} />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Badge variant="outline">{formalCase.taskType || "formal_case"}</Badge>
                      <Badge variant="outline">{formalCase.datasetVersion}</Badge>
                      <Badge variant="outline">{formalCase.runtimeProfile}</Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="grid gap-3 md:grid-cols-2">
                      <div className="rounded-2xl border border-zinc-200 bg-zinc-50 p-4">
                        <div className="text-xs font-medium uppercase tracking-wide text-zinc-500">Prompt File</div>
                        <div className="mt-2 break-all text-sm text-zinc-700">{formalCase.promptFile || "—"}</div>
                      </div>
                      <div className="rounded-2xl border border-zinc-200 bg-zinc-50 p-4">
                        <div className="text-xs font-medium uppercase tracking-wide text-zinc-500">Latest Run</div>
                        <div className="mt-2 break-all text-sm text-zinc-700">
                          {formalCase.latestRun?.runId || "Not started"}
                        </div>
                      </div>
                    </div>

                    <div className="rounded-2xl border border-zinc-200 bg-zinc-50 p-4">
                      <div className="text-xs font-medium uppercase tracking-wide text-zinc-500">How to rerun manually</div>
                      <pre className="mt-2 overflow-auto whitespace-pre-wrap break-words text-xs text-zinc-700">
                        {formalCase.manualCommand}
                      </pre>
                    </div>

                    {formalCase.latestRun ? (
                      <div className="space-y-3 rounded-2xl border border-zinc-200 bg-zinc-50 p-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant="outline">
                            {formalCase.latestRun.completionMode || "status only"}
                          </Badge>
                          {formalCase.latestRun.terminationReason ? (
                            <Badge variant="secondary">{formalCase.latestRun.terminationReason}</Badge>
                          ) : null}
                          {formalCase.latestRun.completedAtUtc ? (
                            <span className="text-xs text-zinc-500">{formalCase.latestRun.completedAtUtc}</span>
                          ) : null}
                        </div>
                        <pre className="max-h-52 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-zinc-200 bg-white p-3 text-sm text-zinc-700">
                          {formalCase.latestRun.conclusionPreview || "No conclusion captured yet."}
                        </pre>
                      </div>
                    ) : null}

                    <div className="flex flex-wrap gap-3">
                      <Button onClick={() => runFormal(formalCase.caseId)} disabled={running !== null || runningFormalCase !== null}>
                        {runningFormalCase === formalCase.caseId ? "Running formal case..." : "Run Formal Case"}
                      </Button>
                      {reportFile ? (
                        <Button asChild variant="outline">
                          <a href={reportFile.href} target="_blank" rel="noreferrer">
                            Open Report
                          </a>
                        </Button>
                      ) : null}
                      {evidenceFile ? (
                        <Button asChild variant="outline">
                          <a href={evidenceFile.href} target="_blank" rel="noreferrer">
                            Open Evidence
                          </a>
                        </Button>
                      ) : null}
                      {traceFile ? (
                        <Button asChild variant="outline">
                          <a href={traceFile.href} target="_blank" rel="noreferrer">
                            Open Tool Trace
                          </a>
                        </Button>
                      ) : null}
                    </div>
                  </CardContent>
                </Card>
              );
            })}
          </div>
        </section>

        <section>
          <SectionTitle title="Ask Your RAG" description="手动输入问题，直接调用本地私有知识检索。适合你自己现场测试，也适合给别人演示。" />
          <div className="grid gap-6 xl:grid-cols-[1.1fr,1fr]">
            <Card className="border-zinc-200 bg-white shadow-sm">
              <CardHeader>
                <CardTitle className="text-zinc-950">Manual Query</CardTitle>
                <CardDescription className="text-zinc-500">可选数据集、过滤条件和 Top-K。推荐先从 RAGPPI 或 CoVUniBind 开始。</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="space-y-2">
                  <div className="text-xs font-medium text-zinc-600">Question</div>
                  <Textarea value={query} onChange={(e) => setQuery(e.target.value)} className="min-h-28 border-zinc-300 bg-white text-zinc-900" />
                </div>
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-zinc-600">Dataset</div>
                    <Select value={dataset} onValueChange={(value: "all" | "ragppi" | "covunibind") => setDataset(value)}>
                      <SelectTrigger className="w-full border-zinc-300 bg-white text-zinc-900">
                        <SelectValue placeholder="Choose dataset" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">All</SelectItem>
                        <SelectItem value="ragppi">RAGPPI</SelectItem>
                        <SelectItem value="covunibind">CoVUniBind</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-zinc-600">Top-K</div>
                    <Input value={topK} onChange={(e) => setTopK(e.target.value)} className="border-zinc-300 bg-white text-zinc-900" />
                  </div>
                  <div className="flex items-end">
                    <Button onClick={askRag} disabled={askLoading} className="w-full">
                      {askLoading ? "Asking..." : "Ask RAG"}
                    </Button>
                  </div>
                </div>
                <div className="space-y-2">
                  <div className="text-xs font-medium text-zinc-600">Optional Filters (one per line)</div>
                  <Textarea
                    value={filtersText}
                    onChange={(e) => setFiltersText(e.target.value)}
                    className="min-h-24 border-zinc-300 bg-white text-zinc-900"
                    placeholder={dataset === "covunibind" ? "epitope_domain=RBD\nPDB_Resolution_A<3.0" : "source=ragppi_ingest.csv"}
                  />
                </div>
              </CardContent>
            </Card>

            <Card className="border-zinc-200 bg-white shadow-sm">
              <CardHeader>
                <CardTitle className="text-zinc-950">Query Result</CardTitle>
                <CardDescription className="text-zinc-500">返回 answer、命中条数和当前查询设置。</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-200 bg-zinc-950 p-4 text-sm text-zinc-50">
                  {askResult?.answer || "Run a manual query to see the answer here."}
                </pre>
                <div className="grid gap-3 sm:grid-cols-3">
                  <MetricCard label="Dataset" value={dataset} />
                  <MetricCard label="Results" value={String(askResult?.result_count ?? "—")} />
                  <MetricCard label="Top-K" value={String(askResult?.top_k ?? topK)} />
                </div>
              </CardContent>
            </Card>
          </div>
        </section>

        <section>
          <SectionTitle title="Manual Query Evidence" description="命中的证据片段和 metadata。" />
          <div className="space-y-3">
            {askResult?.results?.length ? (
              askResult.results.slice(0, 5).map((item, index) => (
                <Card key={`${item.source}-${item.chunk_id}-${index}`} className="border-zinc-200 bg-white shadow-sm">
                  <CardHeader>
                    <CardTitle className="text-sm text-zinc-950">{item.source || `Result ${index + 1}`}</CardTitle>
                    <CardDescription className="text-zinc-500">
                      chunk_id: {item.chunk_id || "—"}
                      {item.score != null ? ` · score: ${Number(item.score).toFixed(3)}` : ""}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <pre className="max-h-44 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-200 bg-zinc-950 p-3 text-xs text-zinc-50">
                      {item.excerpt || "(empty excerpt)"}
                    </pre>
                    <pre className="max-h-36 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-200 bg-zinc-100 p-3 text-[11px] text-zinc-700">
                      {JSON.stringify(item.metadata || {}, null, 2)}
                    </pre>
                  </CardContent>
                </Card>
              ))
            ) : (
              <div className="text-sm text-zinc-500">No manual query results yet.</div>
            )}
          </div>
        </section>

        <section>
          <SectionTitle title="Architecture" description="当前已经跑通的主链路。" />
          <div className="grid gap-4 md:grid-cols-4">
            {[
              ["Public Datasets", "RAGPPI / CoVUniBind"],
              ["RAG Engine", "llm-rag-knowledge-base"],
              ["MCP Bridge", "fbtp-mcp-rag-server"],
              ["Agent Layer", "DeerFlow + custom skills"],
            ].map(([title, desc]) => (
              <Card key={title} className="border-zinc-200 bg-white shadow-sm">
                <CardHeader>
                  <CardTitle className="text-zinc-950">{title}</CardTitle>
                  <CardDescription className="text-zinc-500">{desc}</CardDescription>
                </CardHeader>
              </Card>
            ))}
          </div>
        </section>

        <section>
          <SectionTitle title="Data Flow" description="WSL 数据库 + HTTP MCP + DeerFlow backend + 本地稳定前端。" />
          <Card className="border-zinc-200 bg-white shadow-sm">
            <CardContent className="pt-6">
              <div className="grid gap-4 md:grid-cols-5 text-sm">
                {[
                  "PostgreSQL + pgvector (WSL)",
                  "FBTP HTTP MCP",
                  "DeerFlow LangGraph",
                  "Gateway API",
                  "Local Frontend (C:)"
                ].map((item, idx) => (
                  <div key={item} className="rounded-xl border border-zinc-200 bg-zinc-50 p-4 text-center shadow-sm">
                    <div className="font-medium text-zinc-900">{item}</div>
                    {idx < 4 ? <div className="mt-2 text-cyan-600">→</div> : null}
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        </section>

        <section>
          <SectionTitle title="Open Reports & Artifacts" description="一键打开本地 demo 报告、artifact summary、截图和日志。" />
          <div className="space-y-6">
            <div>
              <div className="mb-3 text-sm font-medium text-zinc-700">Report Files</div>
              <ArtifactLinkGrid files={data?.reportFiles || []} />
            </div>
            <div>
              <div className="mb-3 text-sm font-medium text-zinc-700">
                Latest Artifact Capture {data?.latestArtifactLabel ? `(${data.latestArtifactLabel})` : ""}
              </div>
              <ArtifactLinkGrid files={data?.latestArtifactFiles || []} />
            </div>
            <div>
              <div className="mb-3 text-sm font-medium text-zinc-700">Screenshots</div>
              <ScreenshotGallery files={data?.latestScreenshotFiles || []} />
            </div>
          </div>
        </section>

        <section>
          <SectionTitle title="RAGPPI Demo" description="文本型 RAG / MCP / DeerFlow 联调结果。" />
          <div className="grid gap-6 xl:grid-cols-2">
            <DemoAnswerCard
              title="RAGPPI Answer"
              description="自然语言问题 + 私有知识检索"
              content={data?.ragppiDemo?.answer || data?.ragppiMarkdown}
            />
            <div>
              <SectionTitle title="RAGPPI Tool Trace" />
              <ToolTrace demo={data?.ragppiDemo || null} />
            </div>
          </div>
        </section>

        <section>
          <SectionTitle title="CoVUniBind Structured Demo" description="结构化字段检索与表格总结。" />
          <div className="grid gap-6 xl:grid-cols-2">
            <DemoAnswerCard
              title="CoVUniBind Answer"
              description="结构化样本 + field filters"
              content={data?.covDemo?.answer || data?.covMarkdown}
            />
            <div>
              <SectionTitle title="CoVUniBind Tool Trace" />
              <ToolTrace demo={data?.covDemo || null} />
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
