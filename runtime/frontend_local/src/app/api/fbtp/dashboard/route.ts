import { getDashboardData } from "@/lib/fbtp";

export const runtime = "nodejs";

export async function GET() {
  const data = await getDashboardData();
  return Response.json(data);
}

