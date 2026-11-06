"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState } from "react";

import { EntityChip, SourceChip } from "@/components/graph/chips";
import { QueryError } from "@/components/query-error";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import type { Fact, SpaceId } from "@/lib/types";

export type TableKind = "roles" | "rules";

const ROLE_TYPES = ["role", "department"];
const ROLE_RELATIONS = [
  { predicate: "approves", title: "Approves" },
  { predicate: "responsible_for", title: "Responsible for" },
];
const RULE_SECTIONS = [
  { predicate: "has_deadline", title: "Deadlines" },
  { predicate: "has_limit", title: "Limits" },
  { predicate: "requires", title: "Requirements" },
];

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
        <span className="text-xs text-muted-foreground">{[fact.value, fact.condition].filter(Boolean).join(" · ")}</span>
      )}
      <SourceChip documentId={fact.document_id} filename={fact.filename} page={fact.page} />
    </li>
  );
}

function RolesTable({ facts, onOpen }: { facts: Fact[]; onOpen: (id: string) => void }) {
  const roles = new Map<string, { role: Fact["subject"]; facts: Fact[] }>();
  for (const fact of facts.filter((item) => ROLE_TYPES.includes(item.subject.type))) {
    const row = roles.get(fact.subject.id) ?? { role: fact.subject, facts: [] };
    row.facts.push(fact);
    roles.set(fact.subject.id, row);
  }
  const rows = [...roles.values()].sort((a, b) => a.role.name.localeCompare(b.role.name));
  if (!rows.length) return <Empty />;
  return (
    <table className="w-full text-sm max-lg:block lg:table-fixed">
      <caption className="sr-only">Who approves and is responsible for what</caption>
      <thead className="max-lg:hidden">
        <tr className="border-b text-left text-xs text-muted-foreground">
          <th scope="col" className="w-52 py-2 pr-4 font-medium">Role</th>
          {ROLE_RELATIONS.map(({ title }) => <th key={title} scope="col" className="py-2 pr-4 font-medium">{title}</th>)}
        </tr>
      </thead>
      <tbody className="max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3">
        {rows.map(({ role, facts: items }) => (
          <tr key={role.id} className="border-b align-top max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3 max-lg:rounded-lg max-lg:border max-lg:p-3">
            <th scope="row" className="py-3 pr-4 text-left font-medium max-lg:p-0">
              <EntityChip entity={role} onOpen={onOpen} className="text-sm" />
            </th>
            {ROLE_RELATIONS.map(({ predicate, title }) => {
              const own = items.filter((fact) => fact.predicate === predicate);
              return (
                <td key={predicate} className="py-3 pr-4 max-lg:p-0">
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
    <div className="grid gap-6">
      {sections.map((section) => (
        <section key={section.predicate} aria-label={section.title} className="grid gap-2">
          <h3 className="text-sm font-semibold">
            {section.title} <span className="font-normal text-muted-foreground tabular-nums">{section.facts.length}</span>
          </h3>
          <table className="w-full text-sm max-lg:block lg:table-fixed">
            <caption className="sr-only">{section.title}</caption>
            <thead className="max-lg:hidden">
              <tr className="border-b text-left text-xs text-muted-foreground">
                <th scope="col" className="w-56 py-2 pr-4 font-medium">About</th>
                <th scope="col" className="py-2 pr-4 font-medium">Rule</th>
                <th scope="col" className="w-48 py-2 pr-4 font-medium">Value</th>
                <th scope="col" className="w-64 py-2 font-medium">Source</th>
              </tr>
            </thead>
            <tbody className="max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-3">
              {section.facts.map((fact) => (
                <tr key={fact.id} className="border-b align-top max-lg:grid max-lg:grid-cols-[minmax(0,1fr)] max-lg:gap-2 max-lg:rounded-lg max-lg:border max-lg:p-3">
                  <td className="py-2.5 pr-4 max-lg:p-0">
                    <span className="flex flex-wrap gap-1">
                      <EntityChip entity={fact.subject} onOpen={onOpen} />
                      {fact.object && <EntityChip entity={fact.object} onOpen={onOpen} />}
                    </span>
                  </td>
                  <td className="py-2.5 pr-4 leading-relaxed max-lg:p-0">
                    {fact.statement}
                    {fact.condition && <span className="block text-xs text-muted-foreground">{fact.condition}</span>}
                  </td>
                  <td className="py-2.5 pr-4 font-medium max-lg:p-0">
                    {fact.value && <span className="block text-xs font-medium text-muted-foreground lg:hidden">Value</span>}
                    {fact.value ?? <span className="text-muted-foreground max-lg:hidden">–</span>}
                  </td>
                  <td className="py-2.5 max-lg:p-0">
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

/** Responsibilities and rules as tables or compact cards. */
export function RuleTables({ spaceId, documentId, kind, onOpen }: {
  spaceId: SpaceId;
  documentId: string | null;
  kind: TableKind;
  onOpen: (entityId: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const predicates = (kind === "roles" ? ROLE_RELATIONS : RULE_SECTIONS).map(({ predicate }) => predicate);
  const query = useQuery({
    queryKey: ["facts", spaceId, kind, documentId],
    queryFn: () => {
      const params = new URLSearchParams(predicates.map((predicate) => ["predicate", predicate]));
      if (documentId) params.set("document_id", documentId);
      return api<Fact[]>(`/spaces/${spaceId}/facts?${params}`);
    },
  });
  const facts = (query.data ?? []).filter((fact) => matches(fact, filter));

  return (
    <div className="absolute inset-0 overflow-y-auto">
      <div className="sticky top-0 z-10 flex items-center gap-3 border-b bg-card/95 px-4 py-2.5 backdrop-blur sm:px-6">
        <div className="relative w-full max-w-sm">
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label={kind === "roles" ? "Filter roles" : "Filter rules"} placeholder="Filter…" value={filter}
            onChange={(event) => setFilter(event.target.value)} className="pl-8" />
        </div>
        <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
          {query.data ? `${facts.length} facts` : query.error ? "Unavailable" : "Loading…"}
        </span>
      </div>
      <div className="px-4 py-4 sm:px-6">
        {query.error && <div className="mb-4"><QueryError error={query.error} retry={() => void query.refetch()} /></div>}
        {query.isLoading ? (
          <div className="grid gap-2">{[0, 1, 2].map((key) => <Skeleton key={key} className="h-12" />)}</div>
        ) : !query.data ? null : kind === "roles" ? (
          <RolesTable facts={facts} onOpen={onOpen} />
        ) : (
          <RulesTable facts={facts} onOpen={onOpen} />
        )}
      </div>
    </div>
  );
}
