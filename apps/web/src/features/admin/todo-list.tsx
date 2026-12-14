"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { AnswerMarkdown, CitationList } from "@/features/chat/answer";
import { CitationNumbers, useNumbering } from "@/lib/citation-numbers";
import { SourceChip } from "@/features/graph/chips";
import { Tag } from "@/components/tag";
import { Button, buttonVariants } from "@/components/ui/button";
import { post } from "@/lib/api";
import { formatDate, formatRelative } from "@/lib/format";
import type { Conflict, KnowledgeGap, RatedAnswer } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const REASONS: Record<NonNullable<RatedAnswer["reason"]>, string> = {
  wrong: "Wrong or inaccurate",
  incomplete: "Something is missing",
  outdated: "Out of date",
  off_topic: "Didn't answer the question",
};

/** Ticks an item off or puts it back, with a way to take that back at once. */
function useTick() {
  const queryClient = useQueryClient();
  const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.insights.all });
  return useMutation({
    mutationFn: ({ send }: { send: (done: boolean) => Promise<unknown>; done: boolean }) => send(true),
    onSuccess: (_, { send, done }) => {
      toast.success(done ? "Done." : "Back on the list.", { action: { label: "Undo", onClick: () => void send(false).then(refresh, (error: Error) => toast.error(error.message)) } });
      return refresh();
    },
    onError: (error) => toast.error(error.message),
  });
}

function When({ at }: { at: string }) {
  return <time dateTime={at} title={formatDate(at)} className="text-sm whitespace-nowrap text-muted-foreground">{formatRelative(at)}</time>;
}

/** One thing to look at: its title and one line of detail, with how often and when on the right. */
function Item({ title, detail, count, at, onTick, done, actions, children }: {
  title: string;
  detail?: React.ReactNode;
  count?: string;
  at: string;
  /** Changes whether the item is done, or takes that change back when given false. */
  onTick?: (change: boolean) => Promise<unknown>;
  done?: boolean;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const tick = useTick();
  return (
    <li className="min-w-0 border-b last:border-0">
      <details className="group">
        <summary className="grid min-w-0 cursor-pointer list-none grid-cols-[minmax(0,1fr)_auto_auto] items-start gap-x-4 rounded-lg px-2 py-3 transition-colors hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          <span className="grid min-w-0 justify-items-start gap-1">
            <span className="leading-snug font-medium wrap-anywhere">{title}</span>
            {detail}
          </span>
          <span className="grid justify-items-end gap-0.5 text-right">
            {count && <span className="text-sm font-medium whitespace-nowrap tabular-nums">{count}</span>}
            <When at={at} />
          </span>
          <ChevronRight aria-hidden className="mt-0.5 size-4 text-muted-foreground transition-transform group-open:rotate-90 motion-reduce:transition-none" />
        </summary>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 px-2 pb-4 text-sm">
          {children}
          {onTick && <div className="flex flex-wrap items-center gap-2">
            {actions}
            <Button variant="outline" size="sm" disabled={tick.isPending} onClick={() => tick.mutate({ send: onTick, done: !done })}>
              {done ? "Put back on the list" : "Mark as done"}
            </Button>
          </div>}
        </div>
      </details>
    </li>
  );
}

const review = (ids: string[], done: boolean) => (change: boolean) => post("/insights/reviewed", { message_ids: ids, done: change ? !done : done });

export function GapItem({ gap, done }: { gap: KnowledgeGap; done: boolean }) {
  return (
    <Item title={gap.missing} count={gap.count === 1 ? "1 question" : `${gap.count} questions`} at={gap.last_at}
      done={done} onTick={review(gap.message_ids, done)}
      actions={<>
        <Link href="/documents" className={buttonVariants({ size: "sm" })}>Add a document</Link>
        <Link href={`/chat?${new URLSearchParams({ q: gap.questions[0] })}`} className={buttonVariants({ size: "sm", variant: "outline" })}>Ask it again</Link>
      </>}>
      <div className="grid gap-1.5">
        <p className="text-muted-foreground">{gap.people > 1 ? `Asked by ${gap.people} people` : "Asked by one person"}</p>
        <ul className="grid gap-1.5">{gap.questions.map((question) => <li key={question} className="wrap-anywhere">“{question}”</li>)}</ul>
      </div>
    </Item>
  );
}

export function RatedItem({ item, done }: { item: RatedAnswer; done?: boolean }) {
  const numbers = useNumbering(item.citations.map((citation) => citation.n), [item.answer]);
  return (
    <Item title={item.question} at={item.at} done={done} onTick={done === undefined ? undefined : review([item.message_id], done)}
      detail={item.reason && <Tag>{REASONS[item.reason]}</Tag>}>
      {item.comment && <blockquote className="border-l-2 pl-3">“{item.comment}”</blockquote>}
      <CitationNumbers value={numbers}><div className="rounded-lg bg-muted/50 px-3 py-2">
        <AnswerMarkdown content={item.answer} citations={item.citations} />
        <CitationList citations={item.citations} content={item.answer} />
      </div></CitationNumbers>
    </Item>
  );
}

export function ConflictItem({ conflict, done }: { conflict: Conflict; done: boolean }) {
  const [back, forth] = done ? ["dismiss", "reopen"] : ["reopen", "dismiss"];
  return (
    <Item title={conflict.entity.name} at={conflict.found_at} done={done}
      detail={<span className="line-clamp-2 text-sm wrap-anywhere text-muted-foreground">{conflict.statements.map((statement) => statement.filename).join(" · ")}</span>}
      onTick={(change) => post(`/insights/conflicts/${conflict.id}/${change ? forth : back}`)}>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 md:grid-cols-2">
        {conflict.statements.map((statement) => (
          <div key={statement.document_id} className="grid grid-cols-[minmax(0,1fr)] content-start justify-items-start gap-2 border-l-2 pl-3">
            <p className="leading-relaxed">{statement.statement}</p>
            <SourceChip documentId={statement.document_id} filename={statement.filename} page={statement.page} quote={statement.quote} />
          </div>
        ))}
      </div>
    </Item>
  );
}

/** Documents that wait for an admin, which the Documents page handles. */
export function WaitingItem({ kind, count }: { kind: "review" | "failed"; count: number }) {
  const some = count === 1 ? "1 document" : `${count} documents`;
  return (
    <li className="border-b last:border-0">
      <Link href="/documents" className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 rounded-lg px-2 py-3 transition-colors hover:bg-muted/60">
        <span className="grid gap-1">
          <span className="leading-snug font-medium">{kind === "review" ? `${some} to review` : `${some} couldn't be read`}</span>
          <span className="text-sm text-muted-foreground">{kind === "review" ? "Answers can use them once you approve them." : "Try them again, or upload a better copy."}</span>
        </span>
        <ChevronRight aria-hidden className="mt-0.5 size-4 text-muted-foreground" />
      </Link>
    </li>
  );
}

/** A group of the list under its heading, with how many it holds. */
export function TodoGroup({ title, count, children }: { title: string; count: number; children: React.ReactNode }) {
  return (
    <section aria-label={title} className="grid min-w-0 gap-1">
      <h3 className="flex items-baseline gap-2 px-2 text-sm font-medium text-muted-foreground">
        {title} <span className="text-xs tabular-nums">{count}</span>
      </h3>
      <ul className="grid min-w-0">{children}</ul>
    </section>
  );
}
