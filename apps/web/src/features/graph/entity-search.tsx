"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { TypeDot } from "@/features/graph/type-dot";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { formatPlace } from "@/lib/format";
import type { EntityMatch, Fact, Language, SpaceId } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const DEBOUNCE_MS = 250;
const FACTS_SHOWN = 4;
// Entities found by meaning alone come after the facts, and only a few of them.
const NEAR_SHOWN = 3;

export function chatAbout(spaceId: SpaceId, question: string): string {
  return `/chat?${new URLSearchParams({ q: question, space: spaceId })}`;
}

/** The question an "Ask about this" link fills in, in the language of the user's latest chat. */
export function askAbout(name: string, language: Language): string {
  return language === "id" ? `Apa yang dikatakan dokumen tentang ${name}?` : `What do the documents say about ${name}?`;
}

type Option = { kind: "entity"; entity: EntityMatch } | { kind: "fact"; fact: Fact };

/** A search box suggesting entities by name or alias, and matching facts with `onFact`. */
export function EntitySearch({ spaceId, onSelect, onFact, label = "Find an entity", placeholder, autoFocus, className }: {
  spaceId: SpaceId;
  onSelect: (entity: EntityMatch) => void;
  onFact?: (fact: Fact) => void;
  label?: string;
  placeholder?: string;
  autoFocus?: boolean;
  className?: string;
}) {
  const listId = useId();
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [text]);

  const ready = query.length >= 2;
  const entities = useQuery({
    queryKey: queryKeys.knowledge.entitySearch(spaceId, query),
    queryFn: () => api<EntityMatch[]>(`/spaces/${spaceId}/entities?${new URLSearchParams({ q: query })}`),
    enabled: ready,
    staleTime: 60_000,
  });
  const facts = useQuery({
    queryKey: queryKeys.knowledge.factSearch(spaceId, query),
    queryFn: () => api<Fact[]>(`/spaces/${spaceId}/facts?${new URLSearchParams({ q: query, limit: String(FACTS_SHOWN) })}`),
    enabled: ready && onFact !== undefined,
    staleTime: 60_000,
  });
  const named = (entities.data ?? []).filter((entity) => entity.match !== "meaning");
  const near = (entities.data ?? []).filter((entity) => entity.match === "meaning");
  const options: Option[] = !ready
    ? []
    : onFact
      ? [
          ...named.map((entity) => ({ kind: "entity" as const, entity })),
          ...(facts.data ?? []).map((fact) => ({ kind: "fact" as const, fact })),
          ...near.slice(0, NEAR_SHOWN).map((entity) => ({ kind: "entity" as const, entity })),
        ]
      : [...named, ...near].map((entity) => ({ kind: "entity" as const, entity }));
  const loading = entities.isLoading || (onFact !== undefined && facts.isLoading);
  const failed = entities.isError || (onFact !== undefined && facts.isError);
  const showList = open && ready && !loading;
  // A rule separates the facts from the entities around them.
  const breaks = new Set(options.flatMap((option, index) => (index > 0 && option.kind !== options[index - 1].kind ? [index] : [])));

  function choose(option: Option) {
    if (option.kind === "entity") onSelect(option.entity);
    else onFact?.(option.fact);
    setText("");
    setQuery("");
    setOpen(false);
  }

  return (
    <div className={cn("relative w-full sm:w-80", className)}>
      <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input
        role="combobox"
        aria-label={label}
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && options[active] ? `${listId}-${active}` : undefined}
        placeholder={placeholder ?? (onFact ? "Find a topic…" : "Find an entity…")}
        value={text}
        autoFocus={autoFocus}
        className="pl-8"
        onChange={(event) => {
          setText(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            setActive((current) => (current + step + options.length) % Math.max(options.length, 1));
          } else if (event.key === "Enter" && options[active]) {
            event.preventDefault();
            choose(options[active]);
          } else if (event.key === "Escape") {
            setOpen(false);
          }
        }}
      />
      {showList && (
        <div className="absolute inset-x-0 top-full z-30 mt-1 overflow-hidden rounded-lg border bg-popover shadow-md sm:min-w-96">
          <ul id={listId} role="listbox" aria-label="Suggestions" className="max-h-96 overflow-y-auto p-1">
            {options.map((option, index) => (
              <li key={option.kind === "entity" ? option.entity.id : option.fact.id} id={`${listId}-${index}`} role="option"
                aria-selected={index === active}
                // Choosing on mouse down keeps the input from losing focus first.
                onMouseDown={(event) => {
                  event.preventDefault();
                  choose(option);
                }}
                onMouseEnter={() => setActive(index)}
                className={cn("cursor-pointer rounded-md px-2 py-1.5 text-sm pointer-coarse:py-2.5",
                  index === active && "bg-accent text-accent-foreground",
                  breaks.has(index) && "mt-1 border-t pt-2")}>
                {option.kind === "entity" ? (
                  <span className="flex items-center gap-2">
                    <TypeDot type={option.entity.type} />
                    <span className="grid min-w-0 flex-1">
                      <span className="truncate">{option.entity.name}</span>
                      {option.entity.aliases.length > 0 && (
                        <span className="truncate text-xs text-muted-foreground">Also called {option.entity.aliases.slice(0, 2).join(", ")}</span>
                      )}
                    </span>
                    <span className="shrink-0 text-xs text-muted-foreground">{option.entity.type}</span>
                  </span>
                ) : (
                  <span className="grid gap-0.5">
                    <span className="line-clamp-2">{option.fact.statement}</span>
                    <span className="flex min-w-0 gap-3 text-xs text-muted-foreground">
                      <span className="min-w-0 flex-1 truncate">{option.fact.filename}</span>
                      <span className="shrink-0 tabular-nums">{formatPlace(option.fact)}</span>
                    </span>
                  </span>
                )}
              </li>
            ))}
          </ul>
          {failed ? (
            <p role="alert" className="px-3 py-2.5 text-sm text-muted-foreground">
              Search is unavailable right now.{" "}
              <button type="button" onMouseDown={(event) => event.preventDefault()}
                onClick={() => { void entities.refetch(); if (onFact) void facts.refetch(); }}
                className="font-medium text-primary hover:underline">
                Try again
              </button>
            </p>
          ) : options.length === 0 && (
            <p className="px-3 py-2.5 text-sm text-muted-foreground">
              Nothing in the graph matches “{query}”.{" "}
              <Link href={chatAbout(spaceId, query)} onMouseDown={(event) => event.preventDefault()}
                className="font-medium text-primary hover:underline">
                Ask in chat
              </Link>
            </p>
          )}
        </div>
      )}
    </div>
  );
}
