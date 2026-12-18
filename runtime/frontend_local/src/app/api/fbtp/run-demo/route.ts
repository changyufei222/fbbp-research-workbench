import { runDemoScript } from "@/lib/fbtp";

export const runtime = "nodejs";
export const maxDuration = 1500;

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as { demo?: "ragppi" | "covunibind" };
    if (body.demo !== "ragppi" && body.demo !== "covunibind") {
      return Response.json({ error: "Invalid demo name" }, { status: 400 });
    }

    const data = await runDemoScript(body.demo);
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

