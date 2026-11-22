import { cookies } from "next/headers";
import { NextRequest, NextResponse } from "next/server";
import { forgetSession, readRefreshToken, rotateSession } from "@/lib/refresh-session";
import { getServerApiUrl } from "@/lib/server-api-url";

const COOKIE_NAME = "mem0_refresh_token";
const COOKIE_OPTIONS = {
  httpOnly: true,
  secure: (process.env.DASHBOARD_URL || "http://localhost:3002").startsWith("https://"),
  sameSite: "lax" as const, path: "/", maxAge: 30 * 24 * 60 * 60,
};

export async function POST() {
  const store = await cookies();
  const token = store.get(COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ error: "No refresh token" }, { status: 401 });
  const result = await rotateSession(token, getServerApiUrl());
  if (result.status !== 200) {
    if (result.status === 401 || result.status === 403) store.delete(COOKIE_NAME);
    return NextResponse.json({ error: "Session refresh unavailable" }, { status: result.status });
  }
  store.set(COOKIE_NAME, result.refresh_token!, COOKIE_OPTIONS);
  return NextResponse.json({ access_token: result.access_token });
}

export async function PUT(request: NextRequest) {
  const token = await readRefreshToken(request);
  if (!token) {
    return NextResponse.json({ error: "Missing refresh token" }, { status: 400 });
  }
  (await cookies()).set(COOKIE_NAME, token, COOKIE_OPTIONS);
  return NextResponse.json({ ok: true });
}

export async function DELETE() {
  const store = await cookies();
  const token = store.get(COOKIE_NAME)?.value;
  if (token) forgetSession(token);
  store.delete(COOKIE_NAME);
  return NextResponse.json({ ok: true });
}
