import { NextResponse } from "next/server";

export async function GET() {
  return NextResponse.json({
    status: "ok",
    service: "web",
    version: "0.1.0",
    git_sha: process.env.CLEARLEDGER_GIT_SHA ?? "dev",
    environment: process.env.CLEARLEDGER_ENV ?? "local",
    timestamp: new Date().toISOString(),
  });
}
