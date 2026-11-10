"use client";

import { KeyRound, LogOut } from "lucide-react";
import Link from "next/link";

import { Avatar } from "@/components/brand";
import { SavedMemories } from "@/components/saved-memories";
import { ThemeControl } from "@/components/theme";
import { Button, buttonVariants } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useAuth, useMe } from "@/lib/auth";
import { SPACE_NAMES, formatDate, formatTokens, formatUsd } from "@/lib/format";
import { cn } from "@/lib/utils";

function StatCard({ title, value, of, hint, progress }: {
  title: string;
  value: string;
  of?: string;
  hint: string;
  progress?: number;
}) {
  return (
    <section className="grid content-start gap-2 rounded-xl border bg-card p-5 shadow-xs" aria-label={title}>
      <h2 className="text-sm text-muted-foreground">{title}</h2>
      <p className="flex items-baseline gap-1.5">
        <span className="text-2xl font-semibold tracking-tight tabular-nums">{value}</span>
        {of && <span className="text-sm text-muted-foreground">{of}</span>}
      </p>
      {progress !== undefined && (
        <Progress value={progress} label={title} barClassName={progress >= 90 ? "bg-amber-500" : undefined} />
      )}
      <p className="text-xs text-muted-foreground">{hint}</p>
    </section>
  );
}

export function AccountPage() {
  const me = useMe();
  const { logout } = useAuth();
  if (!me.data) return null;
  const { user, quota, usage_today: today, usage_total: total } = me.data;

  return (
    <main className="relative flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-3xl gap-5 p-4 sm:p-6">
        <h1 className="text-xl font-semibold tracking-tight">Account</h1>
        <section className="flex flex-wrap items-center gap-4 rounded-xl border bg-card p-5 shadow-xs" aria-label="Profile">
          <Avatar name={user.name} className="size-12 text-base" />
          <div className="min-w-0 flex-1">
            <p className="font-semibold">{user.name}</p>
            <p className="truncate text-sm text-muted-foreground">{user.email}</p>
            <div className="mt-2 flex flex-wrap gap-1.5 text-xs font-medium">
              <span className={cn("rounded-full px-2 py-0.5", user.role === "admin" ? "bg-accent text-accent-foreground" : "bg-muted text-muted-foreground")}>
                {user.role === "admin" ? "Admin" : "User"}
              </span>
              <span className="rounded-full bg-muted px-2 py-0.5 text-muted-foreground">{SPACE_NAMES[user.department]}</span>
              <span className="py-0.5 font-normal text-muted-foreground">Member since {formatDate(user.created_at)}</span>
            </div>
          </div>
          <div className="flex w-full gap-2 sm:w-auto sm:flex-col">
            <Link href="/change-password" className={buttonVariants({ variant: "outline", className: "flex-1" })}>
              <KeyRound /> Change password
            </Link>
            <Button variant="ghost" className="flex-1" onClick={() => logout()}><LogOut /> Log out</Button>
          </div>
        </section>

        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border bg-card p-5 shadow-xs" aria-labelledby="appearance">
          <div>
            <h2 id="appearance" className="text-sm font-semibold">Appearance</h2>
            <p className="text-xs text-muted-foreground">System follows the light or dark setting of this device.</p>
          </div>
          <ThemeControl className="w-full sm:w-auto" />
        </section>

        <SavedMemories />
        <div className="grid gap-4 sm:grid-cols-2">
          <StatCard title="LLM cost today" value={formatUsd(today.cost_usd)} of={`of ${formatUsd(today.limit_usd)}`}
            progress={(today.cost_usd / today.limit_usd) * 100}
            hint={`Your daily limit resets ${formatDate(today.resets_at)}.`} />
          <StatCard title="Chats" value={String(quota.active_chatrooms)} of={`of ${quota.max_chatrooms}`}
            progress={(quota.active_chatrooms / quota.max_chatrooms) * 100}
            hint="Delete a chat to free its slot." />
          {quota.max_pending_uploads !== null && (
            <StatCard title="Upload slots in review" value={String(quota.pending_uploads)} of={`of ${quota.max_pending_uploads}`}
              progress={(quota.pending_uploads / quota.max_pending_uploads) * 100}
              hint="A slot frees up once an admin reviews the upload, or you withdraw it." />
          )}
          <StatCard title="Total LLM cost" value={formatUsd(total.cost_usd)}
            hint={`${formatTokens(total.input_tokens)} tokens in · ${formatTokens(total.output_tokens)} out, deleted chats included.`} />
        </div>
      </div>
    </main>
  );
}
