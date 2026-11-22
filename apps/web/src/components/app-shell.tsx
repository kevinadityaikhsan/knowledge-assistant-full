"use client";

import { useQuery } from "@tanstack/react-query";
import { Brain, ChevronDown, FileText, Lightbulb, LogOut, MessageSquare, Monitor, Moon, Network, ShieldCheck, Settings, Sun, UserRound, Users } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import { useEffect } from "react";

import { Avatar, Logo } from "@/components/brand";
import { DocumentViewerProvider } from "@/components/document-viewer";
import { documentsPath } from "@/components/documents/views";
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
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api";
import { useAuth, useMe } from "@/lib/auth";
import { DEFAULT_SPACE_ID, useSpaces } from "@/lib/catalogs";
import type { KnowledgeDocument, Page, User } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

interface NavItem {
  href: string;
  label: string;
  short: string;
  icon: React.ComponentType<{ className?: string }>;
  match?: string;
}

const NAV: NavItem[] = [
  { href: "/chat", label: "Chat", short: "Chat", icon: MessageSquare },
  { href: "/documents", label: "Documents", short: "Documents", icon: FileText, match: "/document" },
  { href: "/graph/default", label: "Knowledge graph", short: "Graph", icon: Network, match: "/graph" },
];
const USERS: NavItem = { href: "/admin/users", label: "Users", short: "Users", icon: Users };
const SETTINGS: NavItem = { href: "/admin/settings", label: "Settings", short: "Settings", icon: Settings };
const INSIGHTS: NavItem = { href: "/admin/insights", label: "Insights", short: "Insights", icon: Lightbulb };
// Phones group the admin pages under one tab.
const ADMIN: NavItem = { href: "/admin/users", label: "Admin", short: "Admin", icon: ShieldCheck, match: "/admin" };
const THEMES = [
  { value: "light", label: "Light", icon: Sun },
  { value: "dark", label: "Dark", icon: Moon },
  { value: "system", label: "System", icon: Monitor },
] as const;

function UserMenu({ user, mobile = false }: { user: User; mobile?: boolean }) {
  const { logout } = useAuth();
  const { theme, setTheme } = useTheme();
  const router = useRouter();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        className={cn("transition-colors hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-expanded:bg-muted",
          mobile ? "flex flex-col items-center gap-1 pt-2 pb-2.5 text-[11px] font-medium text-muted-foreground" : "flex items-center gap-2 rounded-full py-1 pr-2 pl-1 text-sm")}
        aria-label={`Account menu for ${user.name}`}>
        {mobile ? <>
          <span className="flex h-7 w-14 items-center justify-center"><UserRound aria-hidden className="size-5" /></span>
          Account
        </> : <>
          <Avatar name={user.name} />
          <span className="hidden max-w-40 truncate font-medium xl:inline">{user.name}</span>
          <ChevronDown aria-hidden className="size-3.5 text-muted-foreground" />
        </>}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuGroup>
          <DropdownMenuLabel className="grid gap-0.5 px-2 py-1.5">
            <span className="truncate text-sm font-medium text-foreground">{user.name}</span>
            <span className="truncate text-xs font-normal text-muted-foreground">{user.email}</span>
          </DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={() => router.push("/account")}><UserRound /> Account and usage</DropdownMenuItem>
        <DropdownMenuItem onClick={() => router.push("/memories")}><Brain /> Saved memories</DropdownMenuItem>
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

function ReviewCount({ count, className }: { count: number; className?: string }) {
  return (
    <span className={cn("rounded-full px-1.5 text-xs font-semibold tabular-nums", className)} aria-label={`${count} waiting for review`}>
      {count}
    </span>
  );
}

/** Signed-in frame: navigation, plus redirects to login or to the required password change. */
export function AppShell({ children }: { children: React.ReactNode }) {
  const { status } = useAuth();
  const me = useMe();
  const router = useRouter();
  const pathname = usePathname();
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

  const graphSpace = spaces.data?.find((space) => space.indexed_documents > 0)?.id ?? DEFAULT_SPACE_ID;
  const mainNav = NAV.map((item) => item.match === "/graph" ? { ...item, href: `/graph/${graphSpace}` } : item);
  const nav: NavItem[] = admin ? [...mainNav, USERS, INSIGHTS, SETTINGS] : mainNav;
  const phoneNav: NavItem[] = admin ? [...mainNav, ADMIN] : mainNav;
  const reviews = pending.data?.total ?? 0;
  const current = (item: NavItem) => pathname.startsWith(item.match ?? item.href);
  const pageScroll = pathname === "/admin/users";

  return (
    <div className={cn("flex flex-col", pageScroll ? "min-h-dvh" : "h-dvh")}>
      <header className={cn("hidden h-12 shrink-0 items-center gap-2 border-b bg-card px-4 sm:flex", pageScroll && "sticky top-0 z-20")}>
        <Link href="/chat" className="mr-3 flex items-center gap-2 rounded-md font-semibold tracking-tight">
          <Logo /> <span className="hidden lg:inline">Knowledge Assistant</span>
        </Link>
        <nav aria-label="Main" className="flex flex-1 items-center gap-1">
          {nav.map((item) => {
            const { href, label, short, icon: Icon } = item;
            const active = current(item);
            return (
              <Link key={href} href={href} aria-label={label} title={label} aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground pointer-coarse:min-h-11",
                  active && "bg-accent text-accent-foreground hover:bg-accent hover:text-accent-foreground",
                )}>
                <Icon className="size-4" />
                <span className="hidden lg:inline">{label}</span><span className="lg:hidden">{short}</span>
                {href === "/documents" && reviews > 0 && (
                  <ReviewCount count={reviews} className="bg-amber-100 text-amber-800 dark:bg-amber-400/15 dark:text-amber-300" />
                )}
              </Link>
            );
          })}
        </nav>
        <UserMenu user={me.data.user} />
      </header>
      <div className={cn("flex flex-1", !pageScroll && "min-h-0")}>
        <DocumentViewerProvider>{children}</DocumentViewerProvider>
      </div>
      {/* The account menu shares its actions across desktop and phone navigation. */}
      <nav aria-label="Main" className={cn("grid shrink-0 auto-cols-fr grid-flow-col border-t bg-card sm:hidden", pageScroll && "sticky bottom-0 z-20")}>
        {phoneNav.map((item) => {
          const { href, short, icon: Icon } = item;
          const active = current(item);
          return (
            <Link key={href} href={href} aria-current={active ? "page" : undefined}
              className={cn(
                "flex flex-col items-center gap-1 pt-2 pb-2.5 text-[11px] font-medium text-muted-foreground",
                active && "text-foreground",
              )}>
              <span className={cn("relative flex h-7 w-14 items-center justify-center rounded-full transition-colors",
                active && "bg-accent text-accent-foreground")}>
                <Icon className="size-5" />
                {href === "/documents" && reviews > 0 && (
                  <ReviewCount count={reviews} className="absolute -top-1 right-1.5 min-w-4 bg-amber-500 px-1 text-[10px] leading-4 text-amber-950" />
                )}
              </span>
              {short}
            </Link>
          );
        })}
        <UserMenu user={me.data.user} mobile />
      </nav>
    </div>
  );
}
