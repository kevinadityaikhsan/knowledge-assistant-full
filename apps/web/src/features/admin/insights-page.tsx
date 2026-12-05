"use client";

import { useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";

import { ConflictItem, GapItem, RatedItem, TodoGroup, WaitingItem } from "@/features/admin/todo-list";
import { DocumentUse, UsageSummary } from "@/features/admin/usage-summary";
import { QueryError } from "@/components/query-error";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useSpaces, withDocuments } from "@/lib/catalogs";
import { documentsPath } from "@/lib/documents";
import type { Conflict, DocumentStatus, KnowledgeDocument, KnowledgeGap, Page, RatedAnswer, UsageReport } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const PERIODS = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
] as const;
const LISTS = [
  { value: "todo", label: "To do" },
  { value: "done", label: "Done" },
  { value: "helpful", label: "Helpful answers" },
] as const;
type List = (typeof LISTS)[number]["value"];

const EMPTY: Record<List, string> = {
  todo: "Nothing needs your attention. Gaps, poor ratings and conflicting documents show up here.",
  done: "What you mark as done is kept here.",
  helpful: "No answer was rated helpful in this period.",
};

/** What an admin can do to make answers better, from the gaps, ratings and conflicts people met. */
function Todo({ days, space }: { days: string; space: string | null }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const list = LISTS.find(({ value }) => value === searchParams.get("list"))?.value ?? "todo";
  const done = list === "done";
  const scope = { days, ...(space ? { space_id: space } : {}) };
  const gaps = useQuery({
    queryKey: queryKeys.insights.list("gaps", days, space, list),
    queryFn: () => api<KnowledgeGap[]>(`/insights/gaps?${new URLSearchParams({ ...scope, done: String(done) })}`),
    enabled: list !== "helpful",
  });
  const rated = useQuery({
    queryKey: queryKeys.insights.list("rated", days, space, list),
    queryFn: () => api<RatedAnswer[]>(`/insights/feedback?${new URLSearchParams({ ...scope, rating: list === "helpful" ? "up" : "down", done: String(done) })}`),
  });
  const conflicts = useQuery({
    queryKey: queryKeys.insights.list("conflicts", days, space, list),
    queryFn: () => api<Conflict[]>(`/insights/conflicts?${new URLSearchParams({ ...(space ? { space_id: space } : {}), status: done ? "dismissed" : "open" })}`),
    enabled: list !== "helpful",
  });
  const waiting = (status: DocumentStatus) => ({
    queryKey: queryKeys.documents.list("insights", status, space),
    queryFn: () => api<Page<KnowledgeDocument>>(documentsPath({ statuses: [status], space, pageSize: 1 })),
    enabled: list === "todo",
  });
  const review = useQuery(waiting("pending_review"));
  const failed = useQuery(waiting("failed"));

  const parts = list === "helpful" ? [rated] : list === "done" ? [gaps, rated, conflicts] : [gaps, rated, conflicts, review, failed];
  const error = parts.find((part) => part.error)?.error;
  const loading = parts.some((part) => part.isLoading);
  const waitingDocuments = list === "todo" ? (review.data?.total ?? 0) + (failed.data?.total ?? 0) : 0;
  const shown = (data: unknown[] | undefined) => list === "helpful" ? [] : data ?? [];
  const groups = loading ? [] : [
    waitingDocuments > 0 && <TodoGroup key="waiting" title="Documents waiting for you" count={waitingDocuments}>
      {!!review.data?.total && <WaitingItem kind="review" count={review.data.total} />}
      {!!failed.data?.total && <WaitingItem kind="failed" count={failed.data.total} />}
    </TodoGroup>,
    shown(conflicts.data).length > 0 && <TodoGroup key="conflicts" title="Documents that may disagree" count={shown(conflicts.data).length}>
      {(conflicts.data ?? []).map((conflict) => <ConflictItem key={conflict.id} conflict={conflict} done={done} />)}
    </TodoGroup>,
    shown(gaps.data).length > 0 && <TodoGroup key="gaps" title="Missing from your documents" count={shown(gaps.data).length}>
      {(gaps.data ?? []).map((gap) => <GapItem key={gap.missing} gap={gap} done={done} />)}
    </TodoGroup>,
    !!rated.data?.length && <TodoGroup key="rated" title={list === "helpful" ? "Rated helpful" : "Rated not helpful"} count={rated.data.length}>
      {rated.data.map((item) => <RatedItem key={item.message_id} item={item} done={list === "helpful" ? undefined : done} />)}
    </TodoGroup>,
  ].filter(Boolean);

  return (
    <section aria-label="To improve answers" className="grid min-w-0 content-start gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">To improve answers</h2>
        <SegmentedControl label="Show" options={[...LISTS]} value={list} onChange={(value) => {
          const params = new URLSearchParams(searchParams);
          if (value === "todo") params.delete("list"); else params.set("list", value);
          router.replace(`/admin/insights?${params}`, { scroll: false });
        }} />
      </div>
      {error && <QueryError error={error} retry={() => parts.forEach((part) => { if (part.error) void part.refetch(); })} />}
      {loading ? <div className="grid gap-2">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-14" />)}</div>
        : groups.length ? <div className="grid min-w-0 gap-5">{groups}</div>
          : !error && <p className="py-6 text-sm text-muted-foreground">{EMPTY[list]}</p>}
    </section>
  );
}

/** How the assistant is used, and what would make its answers better, without who asked what. */
export function InsightsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const spaces = useSpaces();
  const names = { all: "All spaces", ...Object.fromEntries(withDocuments(spaces.data, searchParams.get("space")).map(({ id, name }) => [id, name])) };
  const days = PERIODS.find(({ value }) => value === searchParams.get("days"))?.value ?? "30";
  // A space in the address waits for the space list, so its views show that space alone.
  const requested = searchParams.get("space");
  const ready = !requested || spaces.isSuccess;
  const space = requested && spaces.data?.some(({ id }) => id === requested) ? requested : null;
  const usage = useQuery({
    queryKey: queryKeys.insights.list("usage", days, space),
    queryFn: () => api<UsageReport>(`/insights/usage?${new URLSearchParams({ days, ...(space ? { space_id: space } : {}) })}`),
    enabled: ready,
  });

  function choose(name: string, value: string | null) {
    const params = new URLSearchParams(searchParams);
    if (value) params.set(name, value); else params.delete(name);
    router.replace(`/admin/insights${params.size ? `?${params}` : ""}`, { scroll: false });
  }

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-5 p-4 sm:p-6">
        <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <div className="grid flex-1 gap-0.5 max-sm:basis-full">
            <h1 className="text-xl font-semibold tracking-tight">Insights</h1>
            <p className="text-sm text-muted-foreground">Questions are shown without who asked them.</p>
          </div>
          <SegmentedControl label="Period" options={[...PERIODS]} value={days} onChange={(value) => choose("days", value === "30" ? null : value)} />
          <Select value={space ?? "all"} items={names} onValueChange={(value) => choose("space", !value || value === "all" ? null : String(value))}>
            <SelectTrigger aria-label="Space" className="w-44"><SelectValue /></SelectTrigger>
            <SelectContent align="end" alignItemWithTrigger={false}>
              {Object.entries(names).map(([id, name]) => <SelectItem key={id} value={id}><span className="min-w-0 truncate">{name}</span></SelectItem>)}
            </SelectContent>
          </Select>
        </header>
        {!ready && spaces.error && <QueryError error={spaces.error} retry={() => void spaces.refetch()} />}
        {usage.error && <QueryError error={usage.error} retry={() => void usage.refetch()} />}
        {usage.data ? <UsageSummary usage={usage.data} /> : !usage.error && <Skeleton className="h-44" />}
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
          {ready && <Todo days={days} space={space} />}
          {usage.data && <DocumentUse usage={usage.data} />}
        </div>
      </div>
    </main>
  );
}
