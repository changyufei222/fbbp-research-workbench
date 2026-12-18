import { readFile } from "fs/promises";
import path from "path";
import { resolveSafeProjectPath } from "@/lib/fbtp";

export const runtime = "nodejs";

function getContentType(filePath: string) {
  const ext = path.extname(filePath).toLowerCase();
  switch (ext) {
    case ".json":
      return "application/json; charset=utf-8";
    case ".md":
      return "text/markdown; charset=utf-8";
    case ".txt":
    case ".log":
      return "text/plain; charset=utf-8";
    case ".png":
      return "image/png";
    case ".jpg":
    case ".jpeg":
      return "image/jpeg";
    default:
      return "application/octet-stream";
  }
}

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const relativePath = searchParams.get("path");
  if (!relativePath) {
    return Response.json({ error: "Missing path" }, { status: 400 });
  }

  try {
    const filePath = resolveSafeProjectPath(relativePath);
    const buffer = await readFile(filePath);
    return new Response(buffer, {
      headers: {
        "Content-Type": getContentType(filePath),
        "Content-Disposition": `inline; filename="${path.basename(filePath)}"`,
      },
    });
  } catch (error) {
    return Response.json({ error: error instanceof Error ? error.message : "File read failed" }, { status: 404 });
  }
}
