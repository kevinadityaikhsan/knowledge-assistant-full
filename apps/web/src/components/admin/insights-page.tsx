"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, ChevronRight, MessageSquare, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";

import { AdminTabs } from "@/components/admin/admin-tabs";
import { AnswerMarkdown, CitationList } from "@/components/chat/answer";
import { SourceChip } from "@/components/graph/chips";
import { relation } from "@/components/graph/relations";
import { QueryError } from "@/components/query-error";
import { Tag } from "@/components/tag";
import { Button, buttonVariants } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Skeleton } from "@/components/ui/skeleton";
import { useSpaceNames, useSpaces } from "@/lib/catalogs";
import { api, post } from "@/lib/api";
import { formatDate, formatRelative, plainWords } from "@/lib/format";
import type { Conflict, KnowledgeGap, RatedAnswer, SpaceId } from "@/lib/types";
import { useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const TABS = [
  { value: "gaps", label: "Knowledge gaps", short: "Gaps" },
  { value: "rated", label: "Answer feedback", short: "Feedback" },
  { value: "conflicts", label: "Possible conflicts", short: "Conflicts" },
] as const;
const GAP_KINDS: Record<KnowledgeGap["kind"], { label: string; className: string }> = {
  none: { label: "Not covered", className: "bg-red-50 text-red-800 dark:bg-red-400/10 dark:text-red-300" },
  partial: { label: "Partly covered", className: "bg-amber-50 text-amber-900 dark:bg-amber-400/10 dark:text-amber-200" },
  outside: { label: "Outside the spaces", className: "bg-muted text-muted-foreground" },
};
const REASONS: Record<NonNullable<RatedAnswer["reason"]>, string> = {
  wrong: "Wrong or inaccurate",
  incomplete: "Something is missing",
  outdated: "Out of date",
  off_topic: "Didn't answer the question",
};

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-xl border border-dashed p-8 text-center text-sm text-muted-foreground">{children}</p>;
}

function Spaces({ ids }: { ids: SpaceId[] }) {
  const names = useSpaceNames();
  return ids.map((id) => <Tag key={id}>{names[id] ?? id}</Tag>);
}

function Gaps({ items, space }: { items: KnowledgeGap[]; space: string }) {
  if (!items.length) return <Empty>No knowledge gaps were recorded in the last 30 days.</Empty>;
  return (
    <ul className="grid gap-2">
      {items.map((gap) => (
        <li key={`${gap.question}-${gap.kind}`} className="grid min-w-0 gap-3 rounded-xl border bg-card px-4 py-3 sm:grid-cols-[minmax(0,1fr)_10rem]">
          <div className="grid min-w-0 content-start gap-2">
            <p className="text-sm font-medium leading-6 wrap-anywhere">{gap.question}</p>
            {gap.missing && <p className="border-l-2 pl-3 text-sm text-muted-foreground"><span className="font-medium">Missing:</span> {gap.missing}</p>}
            <dl aria-label="Coverage and spaces" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
              <div>
                <dt className="sr-only">Coverage</dt>
                <dd className={cn("rounded-full px-2 py-0.5 font-medium", GAP_KINDS[gap.kind].className)}>{GAP_KINDS[gap.kind].label}</dd>
              </div>
              <div>
                <dt className="sr-only">Spaces</dt>
                <dd className="flex flex-wrap items-center gap-1"><Spaces ids={gap.space_ids} /></dd>
              </div>
            </dl>
          </div>
          <div className="flex items-center justify-between gap-3 border-t pt-3 sm:grid sm:content-between sm:border-t-0 sm:border-l sm:pt-0 sm:pl-4">
            <dl aria-label="Question activity" className="grid gap-1 text-xs">
              <div className="flex flex-wrap items-baseline gap-x-1">
                <dt className="text-muted-foreground">Asked</dt>
                <dd className="font-medium tabular-nums">{gap.count} {gap.count === 1 ? "time" : "times"}</dd>
              </div>
              <div className="flex flex-wrap items-baseline gap-x-1">
                <dt className="text-muted-foreground">Last asked</dt>
                <dd><time dateTime={gap.last_at} title={formatDate(gap.last_at)}>{formatRelative(gap.last_at)}</time></dd>
              </div>
            </dl>
            {gap.kind !== "outside" && (
              <Link href={`/chat?${new URLSearchParams({ q: gap.question, space: space === "all" ? gap.space_ids[0] : space })}`}
                className={buttonVariants({ variant: "ghost", size: "sm", className: "w-fit -ml-2" })}>
                <MessageSquare aria-hidden />Ask it again
              </Link>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

function Rated({ items, rating }: { items: RatedAnswer[]; rating: "up" | "down" }) {
  if (!items.length) return <Empty>No answers were rated {rating} in the last 30 days.</Empty>;
  return (
    <ul className="grid gap-2">
      {items.map((item) => (
        <li key={item.message_id} className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-xl border bg-card px-4 py-3">
          <p className="text-sm font-medium leading-6 wrap-anywhere">{item.question}</p>
          {item.comment && <blockquote className="border-l-2 pl-3 text-sm leading-relaxed">“{item.comment}”</blockquote>}
          <div className="flex flex-wrap items-center gap-2">
            {item.reason && (
              <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-800 dark:bg-red-400/10 dark:text-red-300">
                {REASONS[item.reason]}
              </span>
            )}
            <Spaces ids={item.space_ids} />
            <time dateTime={item.at} title={formatDate(item.at)} className="text-xs text-muted-foreground">Rated {formatRelative(item.at)}</time>
          </div>
          <details className="group border-t pt-2">
            <summary className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-muted-foreground select-none">
              <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" />
              Show the answer
            </summary>
            <div className="mt-2 rounded-lg bg-muted/40 px-3 py-1">
              <AnswerMarkdown content={item.answer} citations={item.citations} />
              <div className="pb-2"><CitationList citations={item.citations} content={item.answer} /></div>
            </div>
          </details>
        </li>
      ))}
    </ul>
  );
}

function Conflicts({ items, status }: { items: Conflict[]; status: "open" | "dismissed" }) {
  const queryClient = useQueryClient();
  const change = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "dismiss" | "reopen" }) => post(`/insights/conflicts/${id}/${action}`),
    onSuccess: (_, { action }) => {
      toast.success(action === "dismiss" ? "The conflict is dismissed." : "The conflict is open again.");
      return queryClient.invalidateQueries({ queryKey: queryKeys.insights.conflicts.all });
    },
    onError: (error) => toast.error(error.message),
  });
  if (!items.length) {
    return (
      <Empty>
        {status === "open"
          ? "No possible conflicts found in the active documents."
          : "No dismissed conflicts."}
      </Empty>
    );
  }
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
      {items.map((conflict) => (
        <li key={conflict.id} className="grid grid-cols-[minmax(0,1fr)] gap-3 rounded-xl border bg-card p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{conflict.entity.name}</span>
            <span className="rounded-full border px-2 py-0.5 text-xs">{relation(conflict.predicate).outgoing}</span>
            <Spaces ids={[conflict.space_id]} />
            <time dateTime={conflict.found_at} title={formatDate(conflict.found_at)} className="text-xs text-muted-foreground md:ml-auto">Found {formatRelative(conflict.found_at)}</time>
          </div>
          <div className="grid grid-cols-[minmax(0,1fr)] gap-3 md:grid-cols-2">
            {conflict.statements.map((statement) => (
              <div key={statement.document_id} className="grid grid-cols-[minmax(0,1fr)] content-start gap-1.5 rounded-lg border p-3 text-sm">
                <p className="leading-relaxed">{statement.statement}</p>
                <blockquote className="border-l-2 pl-2 text-xs text-muted-foreground italic">“{plainWords(statement.quote)}”</blockquote>
                <span><SourceChip documentId={statement.document_id} filename={statement.filename} page={statement.page} /></span>
              </div>
            ))}
          </div>
          <p className="text-sm text-muted-foreground">{conflict.explanation}</p>
          <div className="flex flex-wrap gap-2">
            {conflict.statements.map((statement) => (
              <Link key={statement.document_id} href={`/document/${statement.document_id}`}
                title={statement.filename} className={buttonVariants({ variant: "outline", size: "sm", className: "min-w-0 max-w-full" })}>
                <span className="truncate">Open {statement.filename}</span>
              </Link>
            ))}
            <Button size="sm" variant="ghost" disabled={change.isPending}
              onClick={() => change.mutate({ id: conflict.id, action: status === "open" ? "dismiss" : "reopen" })}>
              {status === "open" ? "Dismiss" : "Reopen"}
            </Button>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Anonymous gaps, answer feedback and possible conflicts in the active documents. */
export function InsightsPage() {
  const spaces = useSpaces();
  const spaceFilter = [{ value: "all", label: "All spaces" }, ...(spaces.data ?? []).map(({ id, name }) => ({ value: id, label: name }))];
  const router = useRouter();
  const searchParams = useSearchParams();
  const tab = TABS.find(({ value }) => value === searchParams.get("tab"))?.value ?? "gaps";
  // A space in the address waits for the space list, so its views show that space alone.
  const requested = searchParams.get("space");
  const ready = !requested || spaces.isSuccess;
  const space = requested && spaces.data?.some(({ id }) => id === requested) ? requested : "all";
  const status = searchParams.get("status") === "dismissed" ? "dismissed" : "open";
  const rating = searchParams.get("rating") === "up" ? "up" : "down";
  const filter = space === "all" ? "" : `space_id=${space}`;
  // Phones name the tabs shortly, so all three fit the screen.
  const phone = useMediaQuery("(max-width: 639px)");
  const tabs = TABS.map(({ value, label, short }) => ({ value, label: phone ? short : label }));

  function navigate(changes: Record<string, string | null>) {
    const params = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(changes)) {
      if (value) params.set(key, value);
      else params.delete(key);
    }
    router.replace(`/admin/insights${params.size ? `?${params}` : ""}`);
  }

  const gaps = useQuery({
    queryKey: queryKeys.insights.gaps(space),
    queryFn: () => api<KnowledgeGap[]>(`/insights/gaps?${filter}`),
    enabled: ready && tab === "gaps",
  });
  const rated = useQuery({
    queryKey: queryKeys.insights.rated(space, rating),
    queryFn: () => api<RatedAnswer[]>(`/insights/feedback?rating=${rating}${filter ? `&${filter}` : ""}`),
    enabled: ready && tab === "rated",
  });
  const conflicts = useQuery({
    queryKey: queryKeys.insights.conflicts.list(space, status),
    queryFn: () => api<Conflict[]>(`/insights/conflicts?${filter}${filter ? "&" : ""}status=${status}`),
    enabled: ready && tab === "conflicts",
  });
  const current = { gaps, rated, conflicts }[tab];

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-5xl grid-cols-[minmax(0,1fr)] gap-4 p-4 sm:p-6">
        <AdminTabs current="/admin/insights" />
        <header className="grid gap-3">
          <div className="grid gap-1">
            <h1 className="text-xl font-semibold tracking-tight">Insights</h1>
            <p className="text-sm text-muted-foreground">Find gaps, review feedback and compare possible policy conflicts.</p>
          </div>
          <div role="group" aria-label="Insights scope" className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg border bg-muted/20 px-3 py-2">
            <div className="flex items-start gap-2">
              <CalendarDays aria-hidden className="size-4 shrink-0 text-muted-foreground" />
              <dl className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                <dt className="text-xs font-medium text-muted-foreground">Gaps and feedback</dt>
                <dd className="text-xs">Last 30 days · Up to 500 matching answers per view</dd>
              </dl>
            </div>
            <div className="flex items-start gap-2">
              <ShieldCheck aria-hidden className="size-4 shrink-0 text-muted-foreground" />
              <dl className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                <dt className="text-xs font-medium text-muted-foreground">Privacy</dt>
                <dd className="text-xs">Questions are shown without who asked them.</dd>
              </dl>
            </div>
          </div>
        </header>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl label="Show" options={tabs} value={tab} onChange={(value) => navigate({ tab: value === "gaps" ? null : value })} />
          <SegmentedControl className="max-w-full flex-wrap [&_button]:min-w-0 [&_button]:max-w-full [&_button]:truncate" label="Space" options={spaceFilter} value={space} onChange={(value) => navigate({ space: value === "all" ? null : value })} />
          {tab === "rated" && (
            <SegmentedControl label="Rating" options={[{ value: "down", label: "Rated down" }, { value: "up", label: "Rated up" }]}
              value={rating} onChange={(value) => navigate({ rating: value === "down" ? null : value })} />
          )}
          {tab === "conflicts" && (
            <SegmentedControl label="Status" options={[{ value: "open", label: "Open" }, { value: "dismissed", label: "Dismissed" }]}
              value={status} onChange={(value) => navigate({ status: value === "open" ? null : value })} />
          )}
        </div>
        {!ready && spaces.error && <QueryError error={spaces.error} retry={() => void spaces.refetch()} />}
        {current.error && <QueryError error={current.error} retry={() => void current.refetch()} />}
        {current.isLoading || (!ready && !spaces.error) ? (
          <div className="grid gap-3">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-24" />)}</div>
        ) : !current.data ? null : tab === "gaps" ? (
          <Gaps items={gaps.data ?? []} space={space} />
        ) : tab === "rated" ? (
          <Rated items={rated.data ?? []} rating={rating} />
        ) : (
          <Conflicts items={conflicts.data ?? []} status={status} />
        )}
      </div>
    </main>
  );
}
