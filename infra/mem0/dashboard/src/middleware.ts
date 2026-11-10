import { NextRequest, NextResponse } from "next/server";

export function middleware(request: NextRequest) {
  const target = new URL(process.env.API_INTERNAL_URL || "http://mem0:8000");
  target.pathname = request.nextUrl.pathname.replace(/^\/mem0-api/, "");
  target.search = request.nextUrl.search;
  return NextResponse.rewrite(target);
}

export const config = { matcher: "/mem0-api/:path*" };
