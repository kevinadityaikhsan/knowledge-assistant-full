"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { Avatar } from "@/components/brand";
import { buttonVariants } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { GroupName } from "@/components/catalog-name";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { patch } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { Tag } from "@/components/tag";
import { formatDate, formatDay, formatUsd } from "@/lib/format";
import { queryKeys } from "@/lib/query-keys";
import type { AnswerLanguage, Me } from "@/lib/types";

const LANGUAGES: { value: AnswerLanguage; label: string }[] = [
  { value: "auto", label: "Automatic" },
  { value: "en", label: "English" },
  { value: "id", label: "Bahasa Indonesia" },
];
const EXPLAINED: Record<AnswerLanguage, string> = {
  auto: "Answers come in the language you write each question in.",
  en: "Answers come in English, even when you write in Indonesian or paste Indonesian text.",
  id: "Answers come in Indonesian, even when you write in English or paste English text from a document.",
};

/** The language answers and suggested questions come in, saved as soon as it is chosen. */
function AnswerLanguageSetting({ value }: { value: AnswerLanguage }) {
  const client = useQueryClient();
  const save = useMutation({
    // Choices saved one after another reach the server in the order they were made.
    scope: { id: "answer-language" },
    mutationFn: (answer_language: AnswerLanguage) => patch<Me>("/me", { answer_language }),
    // The choice shows at once and goes back if it isn't saved.
    onMutate: async (next) => {
      await client.cancelQueries({ queryKey: queryKeys.me });
      const before = client.getQueryData<Me>(queryKeys.me);
      client.setQueryData<Me>(queryKeys.me, (me) => me && { ...me, user: { ...me.user, answer_language: next } });
      return { before };
    },
    onError: (error, _next, context) => {
      client.setQueryData(queryKeys.me, context?.before);
      toast.error(error.message);
    },
    onSuccess: (me) => {
      client.setQueryData(queryKeys.me, me);
      // Suggested questions the server picks come again in the new language.
      void client.invalidateQueries({ queryKey: queryKeys.knowledge.all });
      toast.success("Language for answers saved.");
    },
  });
  return (
    <section className="grid gap-3 rounded-xl border bg-card p-5 shadow-xs" aria-labelledby="answer-language">
      <div className="grid gap-1">
        <h2 id="answer-language" className="font-semibold">Language for answers</h2>
        <p className="text-sm text-muted-foreground">{EXPLAINED[value]}</p>
      </div>
      <SegmentedControl label="Language for answers" options={LANGUAGES} value={value}
        onChange={(next) => next !== value && save.mutate(next)} className="w-full sm:w-fit" />
      <p className="text-xs text-muted-foreground">Suggested questions follow it too. To have one answer in another language, ask for it in your message.</p>
    </section>
  );
}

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
  if (!me.data) return null;
  const { user, quota, usage_today: today, usage_total: total } = me.data;

  return (
    <main className="relative flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,48rem)] gap-5 p-4 sm:p-6">
        <h1 className="text-xl font-semibold tracking-tight">Account</h1>
        <section className="flex flex-wrap items-center gap-4 rounded-xl border bg-card p-5 shadow-xs" aria-label="Profile">
          <Avatar name={user.name} className="size-12 text-base" />
          <div className="min-w-0 flex-1">
            <p className="font-semibold">{user.name}</p>
            <p className="truncate text-sm text-muted-foreground">{user.email}</p>
            <dl className="mt-3 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
              <dt className="text-muted-foreground">Group</dt>
              <dd><GroupName id={user.group_id} />{user.role === "admin" && <Tag className="ml-2">Admin</Tag>}</dd>
              <dt className="text-muted-foreground">Member since</dt>
              <dd>{formatDay(user.created_at)}</dd>
            </dl>
          </div>
          <div className="w-full sm:w-auto">
            <Link href="/change-password" className={buttonVariants({ variant: "outline", className: "w-full" })}>
              <KeyRound /> Change password
            </Link>
          </div>
        </section>

        <AnswerLanguageSetting value={user.answer_language} />

        <div className="grid gap-4 sm:grid-cols-2">
          {today.limit_usd === null
            ? <StatCard title="Used today" value={formatUsd(today.cost_usd)} hint="Admins have no daily limit." />
            : <StatCard title="Used today" value={formatUsd(today.cost_usd)} of={`of ${formatUsd(today.limit_usd)}`}
                progress={today.limit_usd > 0 ? (today.cost_usd / today.limit_usd) * 100 : 100}
                hint={`Questions stop for the day at your limit, which starts again ${formatDate(today.resets_at)}.`} />}
          <StatCard title="Chats" value={String(quota.active_chatrooms)} hint="In your chat list." />
          {quota.max_pending_uploads !== null && (
            <StatCard title="Uploads waiting for review" value={String(quota.pending_uploads)} of={`of ${quota.max_pending_uploads}`}
              progress={quota.max_pending_uploads > 0 ? (quota.pending_uploads / quota.max_pending_uploads) * 100 : 100}
              hint="You can upload more once an admin reviews one, or you withdraw it." />
          )}
          <StatCard title="Used in total" value={formatUsd(total.cost_usd)} hint="Includes chats you deleted." />
        </div>
      </div>
    </main>
  );
}
