"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, FileClock, FileQuestion, FileWarning, FileX, ThumbsDown, ThumbsUp } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { AnswerMarkdown, CitationList } from "@/features/chat/answer";
import { SourceChip } from "@/features/graph/chips";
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

function times(count: number): string {
  return count === 1 ? "once" : count === 2 ? "twice" : `${count} times`;
}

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

function Item({ icon: Icon, title, about, onTick, done, actions, children }: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  about: React.ReactNode;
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
        <summary className="flex min-w-0 cursor-pointer list-none items-start gap-3 rounded-lg px-2 py-3 transition-colors hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <span className="grid min-w-0 flex-1 gap-0.5">
            <span className="leading-snug font-medium wrap-anywhere">{title}</span>
            <span className="text-sm text-muted-foreground">{about}</span>
          </span>
          <ChevronRight aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-90 motion-reduce:transition-none" />
        </summary>
        <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 px-2 pb-4 pl-9 text-sm">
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
    <Item icon={FileQuestion} title={gap.missing} done={done} onTick={review(gap.message_ids, done)}
      actions={<>
        <Link href="/documents" className={buttonVariants({ size: "sm" })}>Add a document</Link>
        <Link href={`/chat?${new URLSearchParams({ q: gap.questions[0] })}`} className={buttonVariants({ size: "sm", variant: "outline" })}>Ask it again</Link>
      </>}
      about={<>Not in your documents · asked {times(gap.count)}{gap.people > 1 && ` by ${gap.people} people`}, <time dateTime={gap.last_at} title={formatDate(gap.last_at)}>{formatRelative(gap.last_at)}</time></>}>
      <div className="grid gap-1">
        <p className="text-muted-foreground">{gap.questions.length === 1 ? "The question" : "The questions"}</p>
        <ul className="grid gap-1.5">{gap.questions.map((question) => <li key={question} className="wrap-anywhere">“{question}”</li>)}</ul>
      </div>
    </Item>
  );
}

export function RatedItem({ item, done }: { item: RatedAnswer; done?: boolean }) {
  const up = done === undefined;
  return (
    <Item icon={up ? ThumbsUp : ThumbsDown} title={item.question} done={done} onTick={up ? undefined : review([item.message_id], done)}
      about={<>{up ? "Rated helpful" : item.reason ? `Rated not helpful: ${REASONS[item.reason].toLowerCase()}` : "Rated not helpful"}, <time dateTime={item.at} title={formatDate(item.at)}>{formatRelative(item.at)}</time></>}>
      {item.comment && <blockquote className="border-l-2 pl-3">“{item.comment}”</blockquote>}
      <div className="rounded-lg bg-muted/50 px-3 py-2">
        <AnswerMarkdown content={item.answer} citations={item.citations} />
        <CitationList citations={item.citations} content={item.answer} />
      </div>
    </Item>
  );
}

export function ConflictItem({ conflict, done }: { conflict: Conflict; done: boolean }) {
  const [back, forth] = done ? ["dismiss", "reopen"] : ["reopen", "dismiss"];
  return (
    <Item icon={FileWarning} title={`Two documents may disagree about ${conflict.entity.name}`} done={done} about={conflict.explanation}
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
  const Icon = kind === "review" ? FileClock : FileX;
  const some = count === 1 ? "1 document" : `${count} documents`;
  return (
    <li className="border-b last:border-0">
      <Link href="/documents" className="flex items-start gap-3 rounded-lg px-2 py-3 transition-colors hover:bg-muted/60">
        <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
        <span className="grid flex-1 gap-0.5">
          <span className="leading-snug font-medium">{kind === "review" ? `Review ${some}` : `${some} couldn't be read`}</span>
          <span className="text-sm text-muted-foreground">{kind === "review" ? "Answers can use them once you approve them" : "Try them again, or upload a better copy"}</span>
        </span>
        <ChevronRight aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
      </Link>
    </li>
  );
}
