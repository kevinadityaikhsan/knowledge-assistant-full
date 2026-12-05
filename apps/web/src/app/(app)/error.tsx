"use client";

import { CircleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";

import { Button, buttonVariants } from "@/components/ui/button";

/** A page that failed while showing, with the sidebar kept so the reader can try again or go elsewhere. */
export default function PageError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => console.error(error), [error]);
  return (
    <main className="grid min-w-0 flex-1 place-content-center justify-items-center gap-3 p-6 text-center">
      <CircleAlert aria-hidden className="size-6 text-destructive" />
      <h1 className="text-lg font-semibold">This page ran into a problem.</h1>
      <p className="max-w-sm text-sm text-balance text-muted-foreground">Your chats and documents are safe. Try again, or carry on from another page.</p>
      <div className="flex flex-wrap justify-center gap-2">
        <Button onClick={retry}>Try again</Button>
        <Link href="/chat" className={buttonVariants({ variant: "outline" })}>Go to chat</Link>
      </div>
    </main>
  );
}
