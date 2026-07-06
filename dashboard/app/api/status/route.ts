import { readFile } from "fs/promises";
import { NextResponse } from "next/server";
import { getStatusFilePath } from "@/lib/statusPath";
import type { BotStatus } from "@/lib/types";

export const dynamic = "force-dynamic";

export async function GET() {
  try {
    const raw = await readFile(getStatusFilePath(), "utf-8");
    const data = JSON.parse(raw) as BotStatus;
    return NextResponse.json(data);
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error";
    return NextResponse.json(
      { error: "status_unavailable", message },
      { status: 503 },
    );
  }
}
