"use client";

import Link from "next/link";
import { useState } from "react";

import type { UsageDay, UsageReport } from "@/lib/types";
import { cn } from "@/lib/utils";

const DAY = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

function dayName(date: string): string {
  return DAY.format(new Date(`${date}T00:00:00Z`));
}

/** How a number compares with the period before, which says nothing when that period was empty. */
function Change({ now, before }: { now: number; before: number }) {
  if (!before) return null;
  if (now === before) return <span className="text-xs text-muted-foreground">same as before</span>;
  return <span className="text-xs text-muted-foreground">{now > before ? "up" : "down"} from {before.toLocaleString("en-US")}</span>;
}

function Figure({ label, value, children }: { label: string; value: string; children?: React.ReactNode }) {
  return (
    <div className="grid content-start gap-0.5">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-2xl leading-tight font-semibold tabular-nums">{value}</dd>
      {children && <dd>{children}</dd>}
    </div>
  );
}

/** Questions on each day, split by whether the answer covered all that was asked. */
function DailyChart({ days }: { days: UsageDay[] }) {
  const [at, setAt] = useState<number | null>(null);
  const most = Math.max(1, ...days.map((day) => day.questions));
  const shown = at === null ? null : days[at];
  return (
    <figure className="grid min-w-0 gap-2">
      <figcaption className="flex min-h-5 flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-live="polite">
        {shown ? (
          <span><span className="font-medium text-foreground">{dayName(shown.date)}</span>: {shown.questions} {shown.questions === 1 ? "question" : "questions"}, {shown.full} answered in full</span>
        ) : <>
          <span className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-xs bg-chart-1" /> Answered in full</span>
          <span className="flex items-center gap-1.5"><span aria-hidden className="size-2.5 rounded-xs bg-chart-2" /> In part or not</span>
        </>}
      </figcaption>
      <div role="img" aria-label={`Questions a day, at most ${most}`} className="flex h-24 items-end gap-px border-b sm:gap-0.5" onPointerLeave={() => setAt(null)}>
        {days.map((day, index) => {
          const rest = day.questions - day.full;
          return (
            <div key={day.date} onPointerEnter={() => setAt(index)} onPointerDown={() => setAt(index)}
              className={cn("flex h-full min-w-0 flex-1 flex-col justify-end gap-px transition-opacity", at !== null && at !== index && "opacity-40")}>
              {rest > 0 && <div className="min-h-0.5 rounded-t-xs bg-chart-2" style={{ height: `${(rest / most) * 100}%` }} />}
              {day.full > 0 && <div className={cn("min-h-0.5 bg-chart-1", !rest && "rounded-t-xs")} style={{ height: `${(day.full / most) * 100}%` }} />}
            </div>
          );
        })}
      </div>
      <p aria-hidden className="flex justify-between text-xs text-muted-foreground"><span>{dayName(days[0].date)}</span><span>Today</span></p>
    </figure>
  );
}

/** Who uses the assistant how much, and how well the documents can answer them. */
export function UsageSummary({ usage }: { usage: UsageReport }) {
  const { questions, people, full, helpful, unhelpful, previous } = usage;
  const ratings = helpful + unhelpful;
  return (
    <section aria-label="Usage" className="grid gap-5 rounded-xl border bg-card p-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-8">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3">
        <Figure label="Questions" value={questions.toLocaleString("en-US")}><Change now={questions} before={previous.questions} /></Figure>
        <Figure label="People asking" value={people.toLocaleString("en-US")}><Change now={people} before={previous.people} /></Figure>
        <Figure label="Answered in full" value={questions ? `${Math.round((full / questions) * 100)}%` : "–"}>
          {previous.questions > 0 && <span className="text-xs text-muted-foreground">{Math.round((previous.full / previous.questions) * 100)}% before</span>}
        </Figure>
        <Figure label="Rated helpful" value={ratings ? `${helpful} of ${ratings}` : "–"}>
          {!ratings && <span className="text-xs text-muted-foreground">no ratings yet</span>}
        </Figure>
      </dl>
      <DailyChart days={usage.daily} />
    </section>
  );
}

/** The documents answers rest on most, and the ones nobody needed. */
export function DocumentUse({ usage }: { usage: UsageReport }) {
  const most = Math.max(1, ...usage.documents.map((doc) => doc.answers));
  return (
    <section aria-label="Documents behind the answers" className="grid min-w-0 content-start gap-3">
      <h2 className="font-semibold">Documents behind the answers</h2>
      {!usage.documents.length && <p className="text-sm text-muted-foreground">No answer used a document in this period.</p>}
      <ul className="grid min-w-0 gap-2.5">
        {usage.documents.map((doc) => (
          <li key={doc.id} className="grid min-w-0 gap-1">
            <span className="flex min-w-0 items-baseline gap-3 text-sm">
              <Link href={`/document/${doc.id}`} title={doc.filename} className="min-w-0 flex-1 truncate hover:underline">{doc.filename}</Link>
              <span className="text-muted-foreground tabular-nums" aria-label={`${doc.answers} answers`}>{doc.answers}</span>
            </span>
            <span aria-hidden className="h-1.5 rounded-r-full bg-chart-1" style={{ width: `${(doc.answers / most) * 100}%` }} />
          </li>
        ))}
      </ul>
      {usage.unused_documents.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
            {usage.unused_documents.length} {usage.unused_documents.length === 1 ? "document was" : "documents were"} never needed
          </summary>
          <ul className="mt-2 grid min-w-0 gap-1.5">
            {usage.unused_documents.map((doc) => <li key={doc.id} className="min-w-0"><Link href={`/document/${doc.id}`} className="block truncate hover:underline">{doc.filename}</Link></li>)}
          </ul>
        </details>
      )}
    </section>
  );
}
