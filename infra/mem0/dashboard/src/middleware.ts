import { NextRequest, NextResponse } from "next/server";

// Operational and service-to-service routes stay inside the Compose network.
const PRIVATE = /^\/(metrics|openapi\.json|docs|redoc|health\/ready|internal)(\/|$)/;

export function middleware(request: NextRequest) {
  const path = request.nextUrl.pathname.replace(/^\/mem0-api/, "");
  if (PRIVATE.test(path)) return new NextResponse(null, { status: 404 });
  const target = new URL(process.env.API_INTERNAL_URL || "http://mem0:8000");
  target.pathname = path;
  target.search = request.nextUrl.search;
  return NextResponse.rewrite(target);
}

export const config = { matcher: "/mem0-api/:path*" };
