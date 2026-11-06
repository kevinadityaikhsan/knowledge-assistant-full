"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, MessageSquare } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";

import { AdminTabs } from "@/components/admin/admin-tabs";
import { AnswerMarkdown, CitationList } from "@/components/chat/answer";
import { SourceChip } from "@/components/graph/chips";
import { relation } from "@/components/graph/relations";
import { Button, buttonVariants } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Skeleton } from "@/components/ui/skeleton";
import { api, post } from "@/lib/api";
import { SPACES, SPACE_NAMES, formatDate, plainWords } from "@/lib/format";
import type { Conflict, KnowledgeGap, RatedDown, SpaceId } from "@/lib/types";
import { useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";

const TABS = [
  { value: "gaps", label: "Knowledge gaps", short: "Gaps" },
  { value: "rated", label: "Rated down", short: "Rated down" },
  { value: "conflicts", label: "Possible conflicts", short: "Conflicts" },
] as const;
type Tab = (typeof TABS)[number]["value"];
const SPACE_FILTER = [{ value: "all", label: "All spaces" }, ...SPACES.map((space) => ({ value: space.id, label: space.name }))];
const GAP_KINDS: Record<KnowledgeGap["kind"], { label: string; className: string }> = {
  none: { label: "Not covered", className: "bg-red-50 text-red-800 dark:bg-red-400/10 dark:text-red-300" },
  partial: { label: "Partly covered", className: "bg-amber-50 text-amber-900 dark:bg-amber-400/10 dark:text-amber-200" },
  outside: { label: "Outside the spaces", className: "bg-muted text-muted-foreground" },
};
const REASONS: Record<NonNullable<RatedDown["reason"]>, string> = {
  wrong: "Wrong or inaccurate",
  incomplete: "Something is missing",
  outdated: "Out of date",
  off_topic: "Didn't answer the question",
};

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-xl border border-dashed p-8 text-center text-sm text-muted-foreground">{children}</p>;
}

/** The spaces as tags, set apart from the dates beside them. */
function Spaces({ ids }: { ids: SpaceId[] }) {
  return ids.map((id) => (
    <span key={id} className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">{SPACE_NAMES[id]}</span>
  ));
}

/** Questions the documents didn't cover: the most asked first, each with what was missing. */
function Gaps({ items, space }: { items: KnowledgeGap[]; space: string }) {
  if (!items.length) return <Empty>No gaps in the last 30 days: the documents covered every question asked.</Empty>;
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
      {items.map((gap) => (
        <li key={`${gap.question}-${gap.kind}`} className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-xl border bg-card p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className={cn("rounded-full px-2 py-0.5 text-xs font-medium", GAP_KINDS[gap.kind].className)}>{GAP_KINDS[gap.kind].label}</span>
            <Spaces ids={gap.space_ids} />
            <span className="text-xs text-muted-foreground tabular-nums">
              Asked {gap.count} {gap.count === 1 ? "time" : "times"} · last {formatDate(gap.last_at)}
            </span>
          </div>
          <p className="font-medium wrap-anywhere">{gap.question}</p>
          {gap.missing && <p className="text-sm text-muted-foreground">Missing: {gap.missing}</p>}
          {gap.kind !== "outside" && (
            <Link href={`/chat?${new URLSearchParams({ q: gap.question, space: space === "all" ? gap.space_ids[0] : space })}`}
              className={buttonVariants({ variant: "ghost", size: "sm", className: "w-fit" })}>
              <MessageSquare /> Ask it again
            </Link>
          )}
        </li>
      ))}
    </ul>
  );
}

function Rated({ items }: { items: RatedDown[] }) {
  if (!items.length) return <Empty>No answers were rated down in the last 30 days.</Empty>;
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
      {items.map((item) => (
        <li key={item.message_id} className="grid grid-cols-[minmax(0,1fr)] gap-2 rounded-xl border bg-card p-4">
          <div className="flex flex-wrap items-center gap-2">
            {item.reason && (
              <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-medium text-red-800 dark:bg-red-400/10 dark:text-red-300">
                {REASONS[item.reason]}
              </span>
            )}
            <Spaces ids={item.space_ids} />
            <span className="text-xs text-muted-foreground">{formatDate(item.at)}</span>
          </div>
          <p className="font-medium wrap-anywhere">{item.question}</p>
          {item.comment && <p className="border-l-2 pl-2 text-sm italic">“{item.comment}”</p>}
          <details className="group">
            <summary className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-muted-foreground select-none">
              <ChevronRight aria-hidden className="size-3.5 transition-transform group-open:rotate-90" />
              Show the answer{item.citations.length > 0 && ` · ${item.citations.length} ${item.citations.length === 1 ? "source" : "sources"}`}
            </summary>
            <div className="mt-2 rounded-lg bg-muted/40 px-3 py-1">
              <AnswerMarkdown content={item.answer} citations={item.citations} />
              <div className="pb-2"><CitationList citations={item.citations} /></div>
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
      return queryClient.invalidateQueries({ queryKey: ["insights", "conflicts"] });
    },
    onError: (error) => toast.error(error.message),
  });
  if (!items.length) {
    return (
      <Empty>
        {status === "open"
          ? "No possible conflicts: the active documents agree wherever they state the same kind of rule."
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
            <span className="text-xs text-muted-foreground">found {formatDate(conflict.found_at)}</span>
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
                className={buttonVariants({ variant: "outline", size: "sm" })}>
                Open {statement.filename}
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

/** What the answers teach admins: gaps to fill with documents, answers users disliked, and
 * documents that may contradict each other. */
export function InsightsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const tab = (searchParams.get("tab") as Tab | null) ?? "gaps";
  const space = searchParams.get("space") ?? "all";
  const status = searchParams.get("status") === "dismissed" ? "dismissed" : "open";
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
    queryKey: ["insights", "gaps", space],
    queryFn: () => api<KnowledgeGap[]>(`/insights/gaps?${filter}`),
    enabled: tab === "gaps",
  });
  const rated = useQuery({
    queryKey: ["insights", "rated", space],
    queryFn: () => api<RatedDown[]>(`/insights/rated-down?${filter}`),
    enabled: tab === "rated",
  });
  const conflicts = useQuery({
    queryKey: ["insights", "conflicts", space, status],
    queryFn: () => api<Conflict[]>(`/insights/conflicts?${filter}${filter ? "&" : ""}status=${status}`),
    enabled: tab === "conflicts",
  });
  const current = { gaps, rated, conflicts }[tab];

  return (
    <main className="relative min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-5xl grid-cols-[minmax(0,1fr)] gap-5 p-4 sm:p-6">
        <AdminTabs current="/admin/insights" />
        <div className="grid gap-1">
          <h1 className="text-xl font-semibold tracking-tight">Insights</h1>
          <p className="text-sm text-muted-foreground">
            What the last 30 days of answers say about the documents: questions they didn’t cover, answers people rated down,
            and rules two documents may state differently. Questions are shown without who asked them.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <SegmentedControl label="Show" options={tabs} value={tab} onChange={(value) => navigate({ tab: value === "gaps" ? null : value })} />
          <SegmentedControl label="Space" options={SPACE_FILTER} value={space} onChange={(value) => navigate({ space: value === "all" ? null : value })} />
          {tab === "conflicts" && (
            <SegmentedControl label="Status" options={[{ value: "open", label: "Open" }, { value: "dismissed", label: "Dismissed" }]}
              value={status} onChange={(value) => navigate({ status: value === "open" ? null : value })} />
          )}
        </div>
        {current.isLoading ? (
          <div className="grid gap-3">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-24" />)}</div>
        ) : current.error ? (
          <p className="text-sm text-muted-foreground">{current.error.message}</p>
        ) : tab === "gaps" ? (
          <Gaps items={gaps.data ?? []} space={space} />
        ) : tab === "rated" ? (
          <Rated items={rated.data ?? []} />
        ) : (
          <Conflicts items={conflicts.data ?? []} status={status} />
        )}
      </div>
    </main>
  );
}
