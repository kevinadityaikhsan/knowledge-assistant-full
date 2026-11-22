"use client";

import { formatDate, formatTokens, formatUsd } from "@/lib/format";
import type { KnowledgeDocument } from "@/lib/types";

export const REJECTIONS: Record<string, string> = {
  entity_not_in_text: "names not in the text",
  quote_not_in_text: "quotes not in the text",
  number_not_in_quote: "values not in the quote",
  number_not_in_text: "conditions not in the text",
  unknown_entity: "facts about unknown entities",
  no_object_or_value: "facts without an object or value",
  this_document: "the document itself",
};

export function KnowledgeField({ knowledge }: { knowledge: NonNullable<KnowledgeDocument["knowledge"]> }) {
  const rejected = Object.entries(knowledge.rejected);
  const total = rejected.reduce((sum, [, count]) => sum + count, 0);
  return (
    <DocumentMetrics title="Knowledge graph" rows={[
      ["Entities", formatTokens(knowledge.entities)],
      ["Facts", formatTokens(knowledge.facts)],
      ["Joined entities", formatTokens(knowledge.merged)],
      ["Set aside by checks", formatTokens(total), rejected.map(([reason, count]) => `${count} ${REJECTIONS[reason] ?? reason}`).join(", ") || undefined],
    ]} />
  );
}

export function UsageField({ usage }: { usage: NonNullable<KnowledgeDocument["usage"]> }) {
  return (
    <DocumentMetrics title="LLM usage in total" rows={[
      ["Cost", formatUsd(usage.cost_usd)],
      ["Input tokens", formatTokens(usage.input_tokens)],
      ["Output tokens", formatTokens(usage.output_tokens)],
    ]} />
  );
}

export function DocumentMetrics({ title, rows }: { title: string; rows: [string, string, string?][] }) {
  return (
    <section aria-label={title} className="grid min-w-0 content-start gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      <dl className="divide-y rounded-lg border bg-muted/20">
        {rows.map(([label, value, hint]) => (
          <div key={label} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-3 px-3 py-2.5">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd title={hint} className="text-right text-sm font-medium whitespace-nowrap tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function DocumentActivity({ document }: { document: KnowledgeDocument }) {
  const events = [
    { label: "Uploaded", by: document.uploaded_by.name, at: document.uploaded_at },
    { label: "Reviewed", by: document.reviewed_by?.name, at: document.reviewed_at },
    { label: document.status === "failed" ? "Attempt ended" : "Indexed", by: null, at: document.processing.finished_at },
  ];
  return (
    <dl className="@container divide-y rounded-lg border bg-muted/20">
      {events.map(({ label, by, at }) => (by || at) && (
        <div key={label} className="grid grid-cols-[4.5rem_minmax(0,1fr)] items-baseline gap-x-3 gap-y-1 px-3 py-2.5 @lg:grid-cols-[4.5rem_minmax(0,1fr)_auto]">
          <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
          <dd className="contents text-sm">
            {by && <span className="min-w-0 font-medium wrap-anywhere">{by}</span>}
            {at && <time dateTime={at} className="col-span-full text-xs text-muted-foreground tabular-nums @lg:col-span-1 @lg:col-start-3 @lg:row-start-1 @lg:text-right">{formatDate(at)}</time>}
          </dd>
        </div>
      ))}
    </dl>
  );
}
