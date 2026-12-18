import { runFormalCase } from "@/lib/fbtp";

export const runtime = "nodejs";
export const maxDuration = 1500;

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as { caseId?: string };
    if (!body.caseId?.trim()) {
      return Response.json({ error: "caseId is required" }, { status: 400 });
    }

    const data = await runFormalCase(body.caseId.trim());
    return Response.json(data);
  } catch (error) {
    return Response.json(
      {
        error: error instanceof Error ? error.message : "Unknown error",
      },
      { status: 500 }
    );
  }
}
