"use client";

import Link from "next/link";

import { useMe } from "@/lib/auth";

/** Shows admin pages only to admins, as the API refuses their requests to anyone else. */
export function AdminOnly({ children }: { children: React.ReactNode }) {
  const me = useMe();
  if (!me.data) return null;
  if (me.data.user.role === "admin") return children;
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
      <p className="text-sm text-muted-foreground">This page is for admins.</p>
      <Link href="/chat" className="text-sm font-medium text-primary hover:underline">Back to chat</Link>
    </main>
  );
}
