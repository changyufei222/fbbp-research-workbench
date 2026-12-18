import { askRagQuestion } from "@/lib/fbtp";

export const runtime = "nodejs";
export const maxDuration = 300;

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as {
      query?: string;
      dataset?: "all" | "ragppi" | "covunibind";
      filters?: string[];
      topK?: number;
      includeEvidence?: boolean;
      answerMode?: string;
    };

    if (!body.query?.trim()) {
      return Response.json({ error: "Query is required" }, { status: 400 });
    }

    const result = await askRagQuestion({
      query: body.query.trim(),
      dataset: body.dataset ?? "all",
      filters: body.filters ?? [],
      topK: body.topK ?? 5,
      includeEvidence: body.includeEvidence ?? true,
      answerMode: body.answerMode ?? "extractive",
    });

    return Response.json(result);
  } catch (error) {
    return Response.json(
      { error: error instanceof Error ? error.message : "Ask RAG failed" },
      { status: 500 }
    );
  }
}
