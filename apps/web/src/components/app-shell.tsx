"use client";

import { useQuery } from "@tanstack/react-query";
import { Brain, ChevronsUpDown, FileText, Lightbulb, LogOut, Menu, Monitor, Moon, Network, PanelLeft, Settings, SquarePen, Sun, UserRound, Users } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import { createContext, useContext, useEffect, useState } from "react";

import { Avatar, Logo } from "@/components/brand";
import { DocumentViewerProvider } from "@/components/document-viewer";
import { documentsPath } from "@/lib/documents";
import { QueryError } from "@/components/query-error";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useAuth, useMe } from "@/lib/auth";
import { DEFAULT_SPACE_ID, useSpaces } from "@/lib/catalogs";
import type { KnowledgeDocument, Page, User } from "@/lib/types";
import { useMediaQuery } from "@/lib/use-media-query";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

interface NavItem {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  match?: string;
}

const NAV: NavItem[] = [
  { href: "/documents", label: "Documents", icon: FileText, match: "/document" },
  { href: "/graph/default", label: "Knowledge graph", icon: Network, match: "/graph" },
];
const ADMIN: NavItem[] = [
  { href: "/admin/users", label: "Users", icon: Users },
  { href: "/admin/insights", label: "Insights", icon: Lightbulb },
  { href: "/admin/settings", label: "Settings", icon: Settings },
];
const THEMES = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const;

const OpenSidebar = createContext<(() => void) | null>(null);

const ReadingContext = createContext<(reading: boolean) => void>(() => undefined);

/** Narrows the sidebar while a document is read beside the page, where both would be cramped. */
export function useReading(reading: boolean) {
  const setReading = useContext(ReadingContext);
  useEffect(() => {
    setReading(reading);
    return () => setReading(false);
  }, [reading, setReading]);
}

/** Opens the sidebar on screens too narrow to keep it beside the page. */
export function SidebarButton() {
  const open = useContext(OpenSidebar);
  return open && <Button variant="ghost" size="icon" aria-label="Open the menu" onClick={open}><Menu /></Button>;
}

function UserMenu({ user, compact }: { user: User; compact: boolean }) {
  const { logout } = useAuth();
  const { theme, setTheme } = useTheme();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger aria-label={`Account menu for ${user.name}`}
        className={cn("flex items-center gap-2.5 rounded-lg p-1.5 text-left text-sm transition-colors hover:bg-sidebar-accent focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-expanded:bg-sidebar-accent",
          !compact && "w-full")}>
        <Avatar name={user.name} />
        {!compact && <>
          <span className="min-w-0 flex-1 truncate font-medium">{user.name}</span>
          <ChevronsUpDown aria-hidden className="size-3.5 text-muted-foreground" />
        </>}
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="w-60">
        <DropdownMenuGroup>
          <DropdownMenuLabel className="grid gap-0.5 px-2 py-1.5">
            <span className="truncate text-sm font-medium text-foreground">{user.name}</span>
            <span className="truncate text-xs font-normal text-muted-foreground">{user.email}</span>
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem render={<Link href="/account" />}><UserRound /> Account and usage</DropdownMenuItem>
        <DropdownMenuItem render={<Link href="/memories" />}><Brain /> Saved memories</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>Theme</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={theme ?? "system"} onValueChange={(value) => setTheme(String(value))}>
            {THEMES.map(({ value, label, icon: Icon }) => (
              <DropdownMenuRadioItem key={value} value={value}><Icon /> {label}</DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => logout()}><LogOut /> Log out</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function NavLink({ item, active, compact, badge = 0 }: { item: NavItem; active: boolean; compact: boolean; badge?: number }) {
  const Icon = item.icon;
  return (
    <Link href={item.href} aria-label={item.label} title={compact ? item.label : undefined} aria-current={active ? "page" : undefined}
      className={cn("relative flex h-9 items-center gap-2.5 rounded-lg text-sm transition-colors hover:bg-sidebar-accent pointer-coarse:h-11",
        compact ? "w-10 justify-center" : "px-2.5", active && "bg-sidebar-accent font-medium text-sidebar-accent-foreground")}>
      <Icon className="size-4 shrink-0" />
      {!compact && item.label}
      {badge > 0 && <span aria-label={`${badge} waiting for review`}
        className={cn("rounded-full bg-mark px-1.5 text-xs font-semibold text-mark-foreground tabular-nums", compact ? "absolute -top-0.5 -right-0.5" : "ml-auto")}>
        {badge}
      </span>}
    </Link>
  );
}

/** Signed-in frame: the sidebar, plus redirects to login or to the required password change. */
export function AppShell({ chats, children }: { chats: React.ReactNode; children: React.ReactNode }) {
  const { status } = useAuth();
  const me = useMe();
  const router = useRouter();
  const pathname = usePathname();
  const beside = useMediaQuery("(min-width: 1024px)");
  const roomy = useMediaQuery("(min-width: 1280px)");
  const spacious = useMediaQuery("(min-width: 1600px)");
  const [reading, setReading] = useState(false);
  // The reader's own choice, or else the sidebar is full size where there is room for it.
  const [choice, setChoice] = useState<boolean | null>(null);
  const [menu, setMenu] = useState(false);
  // An account with a temporary password can only change it, so nothing else loads until it has.
  const ready = status === "signed-in" && !!me.data && !me.data.user.must_change_password;
  const spaces = useSpaces(ready);
  const admin = me.data?.user.role === "admin";
  const pending = useQuery({
    queryKey: queryKeys.documents.list("pending-count"),
    queryFn: () => api<Page<KnowledgeDocument>>(documentsPath({ statuses: ["pending_review"], pageSize: 1 })),
    enabled: ready && admin,
    refetchInterval: 60_000,
  });

  useEffect(() => {
    if (status === "signed-out") router.replace("/login");
    if (me.data?.user.must_change_password) router.replace("/change-password");
  }, [status, me.data, router]);

  if (status === "signed-in" && me.error && !me.data) {
    return <main className="mx-auto flex min-h-dvh w-full max-w-lg items-center p-4"><QueryError error={me.error} retry={() => void me.refetch()} /></main>;
  }

  if (status !== "signed-in" || !me.data || me.data.user.must_change_password) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }

  const { user } = me.data;
  const graphSpace = spaces.data?.find((space) => space.indexed_documents > 0)?.id ?? DEFAULT_SPACE_ID;
  const nav = NAV.map((item) => item.match === "/graph" ? { ...item, href: `/graph/${graphSpace}` } : item);
  const pageScroll = pathname === "/admin/users";
  const current = (item: NavItem) => pathname.startsWith(item.match ?? item.href);

  function sidebar(compact: boolean) {
    return <>
      <div className={cn("flex h-12 shrink-0 items-center gap-2", compact ? "justify-center" : "pl-1.5")}>
        {!compact && <Link href="/chat" className="flex min-w-0 flex-1 items-center gap-2 rounded-md font-semibold"><Logo /> <span className="truncate">Knowledge Assistant</span></Link>}
        {beside && <Button variant="ghost" size="icon" className="hover:bg-sidebar-accent" aria-label={compact ? "Widen the sidebar" : "Narrow the sidebar"} onClick={() => setChoice(compact)}><PanelLeft /></Button>}
      </div>
      <Link href="/chat" title={compact ? "New chat" : undefined} aria-label="New chat"
        className={cn("flex h-10 shrink-0 items-center gap-2.5 rounded-lg border bg-card text-sm font-medium shadow-xs transition-colors hover:border-primary/40 pointer-coarse:h-11",
          compact ? "w-10 justify-center" : "px-2.5")}>
        <SquarePen className="size-4 shrink-0 text-primary" />{!compact && "New chat"}
      </Link>
      <nav aria-label="Main" className="grid shrink-0 gap-0.5">
        {nav.map((item) => <NavLink key={item.label} item={item} active={current(item)} compact={compact} badge={item.href === "/documents" ? pending.data?.total : 0} />)}
        {admin && ADMIN.map((item) => <NavLink key={item.label} item={item} active={current(item)} compact={compact} />)}
      </nav>
      <div className="flex min-h-0 flex-1 flex-col">{!compact && chats}</div>
      <UserMenu user={user} compact={compact} />
    </>;
  }

  const compact = !(choice ?? (reading ? spacious : roomy));
  return (
    <OpenSidebar.Provider value={beside ? null : () => setMenu(true)}>
      <div className={cn("flex max-lg:flex-col", pageScroll ? "min-h-dvh" : "h-dvh")}>
        {beside ? (
          <aside aria-label="Sidebar" className={cn("sticky top-0 flex h-dvh shrink-0 flex-col gap-2 border-r bg-sidebar px-2 pb-2 text-sidebar-foreground", compact ? "w-14 items-center" : "w-68")}>
            {sidebar(compact)}
          </aside>
        ) : <>
          {!pathname.startsWith("/chat") && (
            <header className="sticky top-0 z-20 flex h-12 shrink-0 items-center gap-1 border-b bg-card px-2">
              <SidebarButton /><Link href="/chat" className="text-sm font-semibold">Knowledge Assistant</Link>
            </header>
          )}
          <Sheet open={menu} onOpenChange={setMenu}>
            <SheetContent side="left" className="w-80 max-w-[85vw] gap-2 bg-sidebar px-2 pb-2 text-sidebar-foreground"
              onClick={(event) => { if (event.target instanceof Element && event.target.closest("a")) setMenu(false); }}>
              <SheetTitle className="sr-only">Menu</SheetTitle>
              <SheetDescription className="sr-only">Go to a page, or open one of your chats.</SheetDescription>
              {sidebar(false)}
            </SheetContent>
          </Sheet>
        </>}
        <div className={cn("flex min-w-0 flex-1", !pageScroll && "min-h-0")}>
          <ReadingContext.Provider value={setReading}><DocumentViewerProvider>{children}</DocumentViewerProvider></ReadingContext.Provider>
        </div>
      </div>
    </OpenSidebar.Provider>
  );
}
