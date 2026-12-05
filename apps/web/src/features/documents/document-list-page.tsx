"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Inbox, Search } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { DocumentDialog } from "@/features/documents/document-dialog";
import { DocumentRow } from "@/features/documents/document-row";
import { QueryError } from "@/components/query-error";
import { VIEWS } from "@/features/documents/views";
import { documentsPath } from "@/lib/documents";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useSpaces, withDocuments } from "@/lib/catalogs";
import { api } from "@/lib/api";
import type { KnowledgeDocument, Page, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const PAGE_SIZE = 20;

export function DocumentListPage() {
  const spaces = useSpaces();
  const chosen = useSearchParams().get("space");
  const options = [{ value: "all", label: "All spaces" }, ...withDocuments(spaces.data, chosen).map(({ id, name }) => ({ value: id, label: name }))];
  const { view } = useParams<{ view: string }>();
  const definition = VIEWS[view];
  const router = useRouter();
  const searchParams = useSearchParams();
  const space = (searchParams.get("space") as SpaceId | null) ?? null;
  const q = searchParams.get("q") ?? "";
  const requestedPage = Number(searchParams.get("page"));
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
  const onlyMine = searchParams.get("mine") === "true";
  const [search, setSearch] = useState(q);
  const [searched, setSearched] = useState(q);
  // A search the address changes, such as going back, replaces what the box shows.
  if (q !== searched) {
    setSearched(q);
    setSearch(q);
  }
  const [openId, setOpenId] = useState<string | null>(null);

  const documents = useQuery({
    queryKey: queryKeys.documents.list("page", view, space, q, page, onlyMine),
    queryFn: () =>
      api<Page<KnowledgeDocument>>(
        documentsPath({ statuses: definition.statuses, space, q, page, pageSize: PAGE_SIZE, mine: definition.mine || onlyMine }),
      ),
    enabled: definition !== undefined,
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "queued" || d.status === "processing") ? 3000 : false,
  });

  function navigate(changes: Record<string, string | null>) {
    const params = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(changes)) {
      if (value) params.set(key, value);
      else params.delete(key);
    }
    if (!("page" in changes)) params.delete("page");
    router.replace(`/documents/${view}${params.size ? `?${params}` : ""}`);
  }

  // A page past the end, after removals or a shorter list, moves to the last page.
  const lastPage = Math.max(1, Math.ceil((documents.data?.total ?? 0) / PAGE_SIZE));
  const beyond = !!documents.data && page > lastPage;
  useEffect(() => {
    if (!beyond) return;
    const params = new URLSearchParams(searchParams);
    if (lastPage > 1) params.set("page", String(lastPage));
    else params.delete("page");
    router.replace(`/documents/${view}${params.size ? `?${params}` : ""}`);
  }, [beyond, lastPage, router, searchParams, view]);

  if (!definition) {
    return (
      <main className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="text-sm text-muted-foreground">This list doesn&apos;t exist.</p>
        <Link href="/documents" className="text-sm font-medium text-primary hover:underline">Back to documents</Link>
      </main>
    );
  }

  const total = documents.data?.total ?? 0;
  const first = total ? (page - 1) * PAGE_SIZE + 1 : 0;
  const last = Math.min(page * PAGE_SIZE, total);

  return (
    <main className="relative flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl gap-5 p-4 sm:p-6">
        <div className="grid gap-1">
          <Link href="/documents" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
            <ArrowLeft aria-hidden className="size-3.5" /> Documents
          </Link>
          <div className="flex items-baseline gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{definition.title}</h1>
            {documents.data && <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground tabular-nums">{total}</span>}
          </div>
          <p className="text-sm text-muted-foreground">{definition.description}</p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Select value={space ?? "all"} items={Object.fromEntries(options.map(({ value, label }) => [value, label]))}
            onValueChange={(value) => navigate({ space: !value || value === "all" ? null : String(value) })}>
            <SelectTrigger aria-label="Space" className="w-48"><SelectValue /></SelectTrigger>
            <SelectContent align="start" alignItemWithTrigger={false}>
              {options.map(({ value, label }) => <SelectItem key={value} value={value}><span className="min-w-0 truncate">{label}</span></SelectItem>)}
            </SelectContent>
          </Select>
          {!definition.mine && (
            <label className="flex items-center gap-2 text-sm">
              <Checkbox checked={onlyMine} onCheckedChange={(checked) => navigate({ mine: checked === true ? "true" : null })} />
              Only my uploads
            </label>
          )}
          <form role="search" className="relative w-full sm:ml-auto sm:w-72"
            onSubmit={(event) => {
              event.preventDefault();
              navigate({ q: search.trim() || null });
            }}>
            <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input aria-label="Search by file name" placeholder="Search by file name" value={search}
              onChange={(event) => setSearch(event.target.value)} className="bg-card pl-8" />
          </form>
        </div>

        <section className="overflow-hidden rounded-xl border bg-card shadow-xs" aria-label={definition.title}>
          {documents.error && <div className="p-4"><QueryError error={documents.error} retry={() => void documents.refetch()} /></div>}
          {documents.isLoading ? (
            <div className="grid gap-3 p-4">
              {[0, 1, 2, 3].map((key) => <Skeleton key={key} className="h-9 w-full" />)}
            </div>
          ) : documents.isSuccess && documents.data.items.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-4 py-14 text-center text-sm text-muted-foreground">
              <Inbox aria-hidden className="size-6 text-muted-foreground/60" />
              {total ? "No documents on this page." : q ? `No documents match “${q}”.` : definition.empty}
            </div>
          ) : (
            <ul className="divide-y">
              {documents.data?.items.map((document) => (
                <DocumentRow key={document.id} document={document} onOpen={setOpenId}
                  showStatus={definition.statuses.length !== 1} showSpace={!space} />
              ))}
            </ul>
          )}
        </section>

        {(total > PAGE_SIZE || page > 1) && (
          <div className="flex items-center justify-end gap-2 text-sm text-muted-foreground">
            <span className="tabular-nums">{documents.data?.items.length ? `${first}–${last} of ${total}` : `Page ${page}`}</span>
            <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => navigate({ page: String(page - 1) })}>
              Previous
            </Button>
            <Button size="sm" variant="outline" disabled={last >= total} onClick={() => navigate({ page: String(page + 1) })}>
              Next
            </Button>
          </div>
        )}
      </div>
      <DocumentDialog documentId={openId} onClose={() => setOpenId(null)} />
    </main>
  );
}
