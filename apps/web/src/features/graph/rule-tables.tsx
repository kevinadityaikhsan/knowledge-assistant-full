"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";

import { EntityChip, SourceChip } from "@/features/graph/chips";
import { QueryError } from "@/components/query-error";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { Fact, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

export type TableKind = "roles" | "rules";

const ROLE_TYPES = ["role", "department", "organization"];
// The most facts the API returns for one request.
const FACT_LIMIT = 500;
const ROLE_RELATIONS = [
  { predicate: "approves", title: "Approves" },
  { predicate: "responsible_for", title: "Responsible for" },
];
const RULE_SECTIONS = [
  { predicate: "has_deadline", title: "Deadlines" },
  { predicate: "has_limit", title: "Limits" },
  { predicate: "requires", title: "Requirements" },
];

// An inset shadow keeps the pinned header's bottom rule visible during scrolling.
const HEADER = "sticky z-10 bg-muted px-3 py-3 text-sm font-semibold text-foreground shadow-[inset_0_-1px_0_var(--color-border)]";

function matches(fact: Fact, filter: string): boolean {
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  const text = [fact.statement, fact.value, fact.condition, fact.subject.name, fact.object?.name, fact.filename]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return words.every((word) => text.includes(word));
}

/** A fact in a role's cell: what, on which condition, and where it says so, held together by a rule. */
function RoleItem({ fact, onOpen }: { fact: Fact; onOpen: (id: string) => void }) {
  return (
    <li className="grid grid-cols-[minmax(0,1fr)] justify-items-start gap-1 border-l-2 pl-2.5">
      {fact.object ? <EntityChip entity={fact.object} onOpen={onOpen} /> : <span>{fact.statement}</span>}
      {(fact.condition || fact.value) && (
        <span className="text-xs text-muted-foreground">
          {fact.value && <span className="font-medium text-foreground">{fact.value}</span>}
          {fact.value && fact.condition && " · "}
          {fact.condition}
        </span>
      )}
      <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} />
    </li>
  );
}

/** The facts a table lists: the roles table lists facts about roles, departments and organizations alone. */
function shownFacts(kind: TableKind, facts: Fact[], filter: string): Fact[] {
  return facts.filter((fact) => (kind !== "roles" || ROLE_TYPES.includes(fact.subject.type)) && matches(fact, filter));
}

function RolesTable({ facts, onOpen }: { facts: Fact[]; onOpen: (id: string) => void }) {
  const roles = new Map<string, { role: Fact["subject"]; facts: Fact[] }>();
  for (const fact of facts) {
    const row = roles.get(fact.subject.id) ?? { role: fact.subject, facts: [] };
    row.facts.push(fact);
    roles.set(fact.subject.id, row);
  }
  const rows = [...roles.values()].sort((a, b) => a.role.name.localeCompare(b.role.name));
  // A space whose documents state no approvals, for example, shows no Approves column.
  const relations = ROLE_RELATIONS.filter(({ predicate }) => facts.some((fact) => fact.predicate === predicate));
  if (!rows.length) return <Empty />;
  return (
    <table className="w-full text-sm max-lg:block max-lg:pt-4 lg:table-fixed">
      <caption className="sr-only">Who approves and is responsible for what</caption>
      <thead className="max-lg:hidden">
        <tr className="text-left">
          <th scope="col" className={cn(HEADER, "top-0 w-52")}>Role</th>
          {relations.map(({ title }) => <th key={title} scope="col" className={cn(HEADER, "top-0")}>{title}</th>)}
        </tr>
      </thead>
      <tbody className="max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3">
        {rows.map(({ role, facts: items }) => (
          <tr key={role.id} className="border-b align-top max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3 max-lg:rounded-lg max-lg:border max-lg:p-3">
            <th scope="row" className="px-3 py-3 text-left font-medium max-lg:p-0">
              <EntityChip entity={role} onOpen={onOpen} className="text-sm" />
            </th>
            {relations.map(({ predicate, title }) => {
              const own = items.filter((fact) => fact.predicate === predicate);
              return (
                <td key={predicate} className="px-3 py-3 max-lg:p-0">
                  {own.length > 0 && <span className="mb-1 block text-xs font-medium text-muted-foreground lg:hidden">{title}</span>}
                  <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">{own.map((fact) => <RoleItem key={fact.id} fact={fact} onOpen={onOpen} />)}</ul>
                  {own.length === 0 && <span className="text-muted-foreground max-lg:hidden">–</span>}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RulesTable({ facts, onOpen }: { facts: Fact[]; onOpen: (id: string) => void }) {
  const sections = RULE_SECTIONS.map((section) => ({
    ...section,
    facts: facts
      .filter((fact) => fact.predicate === section.predicate)
      .sort((a, b) => a.subject.name.localeCompare(b.subject.name)),
  })).filter((section) => section.facts.length > 0);
  if (!sections.length) return <Empty />;
  return (
    <div className="grid gap-4">
      {sections.map((section) => (
        <section key={section.predicate} aria-label={section.title}>
          <h3 className="sticky top-0 z-20 flex h-10 items-center gap-1.5 bg-card text-sm font-semibold lg:sr-only">
            {section.title} <span className="font-normal text-muted-foreground tabular-nums">{section.facts.length}</span>
          </h3>
          <table className="w-full text-sm max-lg:block lg:table-fixed">
            <caption className="sr-only">{section.title}</caption>
            <thead className="max-lg:hidden">
              <tr className="text-left">
                <th scope="col" className={cn(HEADER, "top-0 w-56")}>About</th>
                <th scope="col" className={cn(HEADER, "top-0")}>
                  <span className="flex items-center gap-2">
                    <span className="sr-only">Rule: </span>{section.title}
                    <span className="rounded-full bg-background px-2 py-0.5 text-xs font-normal text-muted-foreground tabular-nums">{section.facts.length}</span>
                  </span>
                </th>
                <th scope="col" className={cn(HEADER, "top-0 w-48")}>Value</th>
                <th scope="col" className={cn(HEADER, "top-0 w-64")}>Source</th>
              </tr>
            </thead>
            <tbody className="max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3">
              {section.facts.map((fact) => (
                <tr key={fact.id} className="border-b align-top max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-2 max-lg:rounded-lg max-lg:border max-lg:p-3">
                  <td className="px-3 py-2.5 max-lg:p-0">
                    <span className="flex flex-wrap gap-1">
                      <EntityChip entity={fact.subject} onOpen={onOpen} />
                      {fact.object && <EntityChip entity={fact.object} onOpen={onOpen} />}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 leading-relaxed max-lg:p-0">
                    {fact.statement}
                    {fact.condition && <span className="block text-xs text-muted-foreground">{fact.condition}</span>}
                  </td>
                  <td className="px-3 py-2.5 font-medium max-lg:p-0">
                    {fact.value && <span className="block text-xs font-medium text-muted-foreground lg:hidden">Value</span>}
                    {fact.value ?? <span className="text-muted-foreground max-lg:hidden">–</span>}
                  </td>
                  <td className="px-3 py-2.5 max-lg:p-0">
                    <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}

function Empty() {
  return <p className="py-10 text-center text-sm text-muted-foreground">Nothing here matches.</p>;
}

/** The facts of one table, a request the table and its filter share. */
function useRuleFacts(spaceId: SpaceId, kind: TableKind, documentId: string | null) {
  const predicates = (kind === "roles" ? ROLE_RELATIONS : RULE_SECTIONS).map(({ predicate }) => predicate);
  return useQuery({
    queryKey: queryKeys.knowledge.facts(spaceId, kind, documentId),
    queryFn: () => {
      const params = new URLSearchParams([...predicates.map((predicate) => ["predicate", predicate]), ["limit", String(FACT_LIMIT)]]);
      if (documentId) params.set("document_id", documentId);
      return api<Fact[]>(`/spaces/${spaceId}/facts?${params}`);
    },
  });
}

/** The tables' filter and its fact count, in the toolbar so the column headers stay pinned. */
export function RuleFilter({ spaceId, documentId, kind, value, onChange, className }: {
  spaceId: SpaceId;
  documentId: string | null;
  kind: TableKind;
  value: string;
  onChange: (value: string) => void;
  className?: string;
}) {
  const query = useRuleFacts(spaceId, kind, documentId);
  const count = shownFacts(kind, query.data ?? [], value).length;
  return (
    <div className={cn("flex min-w-0 items-center gap-2", className)}>
      <div className="relative min-w-0 flex-1">
        <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input aria-label={kind === "roles" ? "Filter roles" : "Filter rules"} placeholder={kind === "roles" ? "Filter roles…" : "Filter rules…"} value={value}
          onChange={(event) => onChange(event.target.value)} className="pl-8" />
      </div>
      <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
        {query.data ? `${count} facts` : query.error ? "Unavailable" : "Loading…"}
      </span>
    </div>
  );
}

/** Responsibilities and rules as tables or compact cards. */
export function RuleTables({ spaceId, documentId, kind, filter, onOpen }: {
  spaceId: SpaceId;
  documentId: string | null;
  kind: TableKind;
  filter: string;
  onOpen: (entityId: string) => void;
}) {
  const query = useRuleFacts(spaceId, kind, documentId);
  const facts = shownFacts(kind, query.data ?? [], filter);

  return (
    <div className="absolute inset-0 overflow-y-auto">
      <div className="px-4 pb-4 sm:px-6">
        {query.error && <div className="my-4"><QueryError error={query.error} retry={() => void query.refetch()} /></div>}
        {query.data?.length === FACT_LIMIT && (
          <p className="pt-4 text-sm text-muted-foreground">These tables show the first {FACT_LIMIT} facts. Choose a document to see the rest.</p>
        )}
        {query.isLoading ? (
          <div className="grid gap-2 pt-4">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-12" />)}</div>
        ) : !query.data ? null : kind === "roles" ? (
          <RolesTable facts={facts} onOpen={onOpen} />
        ) : (
          <RulesTable facts={facts} onOpen={onOpen} />
        )}
      </div>
    </div>
  );
}
