"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Inbox, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";

import { DocumentDialog } from "@/features/documents/document-dialog";
import { DocumentRow } from "@/features/documents/document-row";
import { DropOverlay, useWindowFileDrop } from "@/features/documents/file-drop";
import { ProcessingStrip } from "@/features/documents/processing";
import { DropZone, UploadDialog } from "@/features/documents/upload-dialog";
import { QueryError } from "@/components/query-error";
import { VIEWS } from "@/features/documents/views";
import { documentsPath } from "@/lib/documents";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { useSpaces, withDocuments } from "@/lib/catalogs";
import type { DocumentStatus, KnowledgeDocument, Page, SpaceId } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

const SECTION_SIZE = 5;
const YOUR_UPLOADS: DocumentStatus[] = ["pending_review", "queued", "processing", "failed", "rejected"];

function viewHref(view: string, space: SpaceId | null) {
  return `/documents/${view}${space ? `?space=${space}` : ""}`;
}

interface SectionProps {
  view: string;
  title?: string;
  statuses?: DocumentStatus[];
  mine?: boolean;
  space: SpaceId | null;
  onOpen: (id: string) => void;
  hideWhenEmpty?: boolean;
  showStatus?: boolean;
  emptyIcon?: boolean;
  empty?: string;
  note?: string;
}

function DocumentSection(props: SectionProps) {
  const { view, title, statuses, mine, space, onOpen, hideWhenEmpty, showStatus, emptyIcon, empty, note } = props;
  const definition = VIEWS[view];
  const query = useQuery({
    queryKey: queryKeys.documents.list("section", view, statuses, mine, space),
    queryFn: () =>
      api<Page<KnowledgeDocument>>(
        documentsPath({ statuses: statuses ?? definition.statuses, mine: mine ?? definition.mine, space, pageSize: SECTION_SIZE }),
      ),
    refetchInterval: 30_000,
  });
  const total = query.data?.total ?? 0;
  if (hideWhenEmpty && total === 0 && !query.error) return null;

  return (
    <section className="overflow-hidden rounded-xl border bg-card shadow-xs" aria-labelledby={`section-${view}`}>
      <header className="flex items-center justify-between gap-3 border-b px-4 py-3">
        <div className="flex items-baseline gap-2">
          <h2 id={`section-${view}`} className="text-sm font-semibold">{title ?? definition.title}</h2>
          <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground tabular-nums">
            {query.error && !query.data ? "—" : total}
          </span>
        </div>
        {note && <span className="ml-auto text-xs text-muted-foreground tabular-nums">{note}</span>}
        {total > 0 && (
          <Link href={viewHref(view, space)}
            className="flex items-center gap-1 rounded-md text-sm font-medium text-primary hover:underline focus-visible:underline focus-visible:outline-none">
            Show all {total} <ArrowRight aria-hidden className="size-3.5" />
          </Link>
        )}
      </header>
      {query.error && <div className="p-4"><QueryError error={query.error} retry={() => void query.refetch()} /></div>}
      {query.isLoading ? (
        <div className="grid gap-3 p-4">
          {[0, 1, 2].map((key) => <Skeleton key={key} className="h-9 w-full" />)}
        </div>
      ) : !query.data ? null : total === 0 ? (
        <div className="flex items-center gap-2 px-4 py-3 text-sm text-muted-foreground">
          {emptyIcon && <Inbox aria-hidden className="size-4 shrink-0 text-muted-foreground/60" />}
          {empty ?? definition.empty}
        </div>
      ) : (
        <ul className="divide-y">
          {query.data?.items.map((document) => (
            <DocumentRow key={document.id} document={document} onOpen={onOpen} showStatus={showStatus} showSpace={!space} />
          ))}
        </ul>
      )}
    </section>
  );
}

function SpacesCard({ space, onSpace }: { space: SpaceId | null; onSpace: (space: SpaceId | null) => void }) {
  const spaces = useSpaces();
  const counts = spaces.data ? Object.fromEntries(spaces.data.map((item) => [item.id, item.indexed_documents])) : null;
  const options = [{ id: null, name: "All spaces" }, ...withDocuments(spaces.data, space)];
  return (
    <section className="grid gap-2 rounded-xl border bg-card p-4 shadow-xs" aria-label="Knowledge spaces">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold">Spaces</h2>
        <span className="text-xs text-muted-foreground">Active documents</span>
      </div>
      {spaces.error && <QueryError error={spaces.error} retry={() => void spaces.refetch()} />}
      <ul className="grid grid-cols-2 gap-1 lg:grid-cols-1">
        {options.map((item) => (
          <li key={item.id ?? "all"}>
            <button type="button" aria-pressed={space === item.id} onClick={() => onSpace(item.id)}
              className="flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-muted aria-pressed:bg-accent aria-pressed:text-accent-foreground">
              <span className="min-w-0 truncate" title={item.name}>{item.name}</span>
              <span className="shrink-0 font-medium tabular-nums">{counts ? item.id ? counts[item.id] ?? 0 : Object.values(counts).reduce((sum, count) => sum + count, 0) : "—"}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ArchiveLink({ view, space, count }: { view: string; space: SpaceId | null; count?: number }) {
  return (
    <li>
      <Link href={viewHref(view, space)}
        className="flex items-center justify-between rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-muted">
        <span>{VIEWS[view].title}</span>
        <span className="flex items-center gap-1 text-muted-foreground tabular-nums">
          {count}
          <ArrowRight aria-hidden className="size-3.5" />
        </span>
      </Link>
    </li>
  );
}

function ArchiveCard({ space, admin }: { space: SpaceId | null; admin: boolean }) {
  const counts = useQuery({
    queryKey: queryKeys.documents.list("archive", space),
    queryFn: async () => {
      const views = ["rejected", "replaced", "deleted"];
      const pages = await Promise.all(
        views.map((view) => api<Page<KnowledgeDocument>>(documentsPath({ statuses: VIEWS[view].statuses, space, pageSize: 1 }))),
      );
      return Object.fromEntries(views.map((view, index) => [view, pages[index].total]));
    },
    enabled: admin,
  });
  return (
    <section className="grid gap-2 rounded-xl border bg-card p-4 shadow-xs" aria-label="More lists">
      <h2 className="text-sm font-semibold">More</h2>
      <ul className="grid gap-1">
        {admin ? (
          <>
            <ArchiveLink view="rejected" space={space} count={counts.data?.rejected} />
            <ArchiveLink view="replaced" space={space} count={counts.data?.replaced} />
            <ArchiveLink view="deleted" space={space} count={counts.data?.deleted} />
          </>
        ) : (
          <ArchiveLink view="mine" space={space} />
        )}
        <ArchiveLink view="all" space={space} />
      </ul>
    </section>
  );
}

export function DocumentsPage() {
  const me = useMe();
  const router = useRouter();
  const admin = me.data?.user.role === "admin";
  const quota = me.data?.quota;
  const [space, setSpace] = useState<SpaceId | null>(null);
  const [search, setSearch] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const [uploadFiles, setUploadFiles] = useState<File[] | null>(null);
  const openUpload = useCallback((files: File[]) => setUploadFiles(files), []);
  const dragging = useWindowFileDrop(openUpload, uploadFiles === null);

  return (
    <main className="relative flex-1 overflow-y-auto">
      <div className="mx-auto grid max-w-6xl gap-5 p-4 sm:p-6">
        <header>
          <h1 className="text-xl font-semibold tracking-tight">Documents</h1>
          <p className="text-sm text-muted-foreground">
            {admin
              ? "Review what people upload, and choose which documents answers can use."
              : "The documents answers come from, and the ones you proposed."}
          </p>
        </header>

        <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_15rem] lg:grid-rows-[auto_1fr]">
          <aside aria-label="Document tools" className="grid gap-4 lg:col-start-2 lg:row-start-1">
            <DropZone compact onFiles={openUpload} />
            <form role="search" className="relative"
              onSubmit={(event) => {
                event.preventDefault();
                const params = new URLSearchParams();
                if (search.trim()) params.set("q", search.trim());
                if (space) params.set("space", space);
                router.push(`/documents/all${params.size ? `?${params}` : ""}`);
              }}>
              <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input aria-label="Search documents by name" placeholder="Search documents by name" value={search}
                onChange={(event) => setSearch(event.target.value)} className="bg-card pl-8" />
            </form>
            <SpacesCard space={space} onSpace={setSpace} />
          </aside>
          <div className="grid min-w-0 grid-cols-1 gap-5 lg:col-start-1 lg:row-start-1 lg:row-span-2">
            <ProcessingStrip key={space ?? "all"} space={space} onOpen={setOpenId} />
            {admin ? (
              <DocumentSection view="review" space={space} onOpen={setOpenId} emptyIcon />
            ) : (
              <DocumentSection view="mine" title="Your uploads" statuses={YOUR_UPLOADS} space={space} onOpen={setOpenId}
                showStatus emptyIcon empty="Nothing in progress. Files you upload show here until answers can use them."
                note={quota?.max_pending_uploads != null
                  ? `You can upload ${Math.max(0, quota.max_pending_uploads - quota.pending_uploads)} more for review`
                  : undefined} />
            )}
            {admin && <DocumentSection view="failed" space={space} onOpen={setOpenId} hideWhenEmpty />}
            <DocumentSection view="active" space={space} onOpen={setOpenId} />
            {admin && <DocumentSection view="inactive" space={space} onOpen={setOpenId} hideWhenEmpty />}
          </div>
          <aside className="lg:col-start-2 lg:row-start-2">
            <ArchiveCard space={space} admin={admin} />
          </aside>
        </div>
      </div>

      <DropOverlay show={dragging} />
      {uploadFiles && <UploadDialog initialFiles={uploadFiles} onClose={() => setUploadFiles(null)} />}
      <DocumentDialog documentId={openId} onClose={() => setOpenId(null)} />
    </main>
  );
}
