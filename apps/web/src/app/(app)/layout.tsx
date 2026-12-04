import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { Skeleton } from "@/components/ui/skeleton";
import { ChatList } from "@/features/chat/chat-list";

// Pages in this group render in the browser once the session is restored.

export default function SignedInLayout({ children }: { children: React.ReactNode }) {
  // The shell and pages read the URL, which is known only at request time.
  return (
    <Suspense fallback={<div className="flex flex-1 items-center justify-center"><Skeleton className="h-8 w-48" /></div>}>
      <AppShell chats={<ChatList />}>{children}</AppShell>
    </Suspense>
  );
}
