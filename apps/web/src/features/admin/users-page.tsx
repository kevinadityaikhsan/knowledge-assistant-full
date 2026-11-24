"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState } from "react";

import { AdminTabs } from "@/features/admin/admin-tabs";
import { Avatar } from "@/components/brand";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { formatUsd } from "@/lib/format";
import type { AdminUser, Page } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";
import { ROLES, GroupSelect, RoleSelect } from "@/features/admin/user-fields";
import { PasswordDialog, CreateUserDialog, DailyLimitDialog } from "@/features/admin/user-dialogs";
import { UserProps, useUserActions, ResetPassword } from "@/features/admin/user-actions";

const PAGE_SIZE = 100;

function UserIdentity({ user }: { user: AdminUser }) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      <Avatar name={user.name} className={user.is_active ? undefined : "bg-muted text-muted-foreground"} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="min-w-0 font-medium whitespace-normal wrap-anywhere">{user.name}</span>
          {user.must_change_password && (
            <span className="rounded-full bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-800 ring-1 ring-amber-600/20 ring-inset dark:bg-amber-400/10 dark:text-amber-300 dark:ring-amber-400/25">
              Temporary password
            </span>
          )}
        </div>
        <span title={user.email} className="block truncate text-xs text-muted-foreground">{user.email}</span>
      </div>
    </div>
  );
}

/** Today's cost against the limit that applies, and the total. */
function CostToday({ user, suffix = "" }: { user: AdminUser; suffix?: string }) {
  const limit = user.usage_today.limit_usd;
  return (
    <>
      {formatUsd(user.usage_today.cost_usd)}{suffix}
      <span className="text-muted-foreground"> {limit === null ? "· no limit" : `of ${formatUsd(limit)}`}</span>
      <span className="block text-xs text-muted-foreground">total {formatUsd(user.usage_total.cost_usd)}</span>
    </>
  );
}

function SignInSwitch({ user, isSelf, update }: Pick<UserProps, "user" | "isSelf"> & ReturnType<typeof useUserActions>) {
  return (
    <Switch checked={user.is_active} disabled={isSelf || update.isPending} aria-label={`${user.name} can sign in`}
      className="data-checked:bg-emerald-600" onCheckedChange={(is_active) => update.mutate({ is_active })} />
  );
}

function UserRow(props: UserProps) {
  const { user, isSelf } = props;
  const actions = useUserActions(props);
  const { update, reset } = actions;
  return (
    <TableRow className={user.is_active ? undefined : "text-muted-foreground"}>
      <TableCell><UserIdentity user={user} /></TableCell>
      <TableCell><GroupSelect label={`Group for ${user.name}`} value={user.group_id} onChange={(group_id) => update.mutate({ group_id })} /></TableCell>
      <TableCell>
        {isSelf ? ROLES[user.role] : <RoleSelect label={`Role for ${user.name}`} value={user.role} onChange={(role) => update.mutate({ role })} />}
      </TableCell>
      <TableCell><SignInSwitch user={user} isSelf={isSelf} {...actions} /></TableCell>
      <TableCell className="text-sm"><CostToday user={user} /></TableCell>
      <TableCell>
        <div className="flex justify-end gap-1">
          <DailyLimitDialog user={user} update={update} variant="ghost" className="size-11" />
          <ResetPassword user={user} isSelf={isSelf} reset={reset} variant="ghost" className="size-11" />
        </div>
      </TableCell>
    </TableRow>
  );
}

/** One account as a card, for phones. */
function UserCard(props: UserProps) {
  const { user, isSelf } = props;
  const actions = useUserActions(props);
  const { update, reset } = actions;
  return (
    <li className={cn("grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3 rounded-xl border bg-card p-4 shadow-xs", !user.is_active && "text-muted-foreground")}>
      <div className="flex items-start justify-between gap-3">
        <UserIdentity user={user} />
        <label className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
          Can sign in <SignInSwitch user={user} isSelf={isSelf} {...actions} />
        </label>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <GroupSelect label={`Group for ${user.name}`} value={user.group_id} onChange={(group_id) => update.mutate({ group_id })} />
        {isSelf
          ? <span className="flex items-center px-2.5 text-sm">{ROLES[user.role]}</span>
          : <RoleSelect label={`Role for ${user.name}`} value={user.role} onChange={(role) => update.mutate({ role })} />}
      </div>
      <div className="flex items-center justify-between gap-3 text-sm">
        <span><CostToday user={user} suffix=" today" /></span>
        <div className="flex shrink-0 gap-2">
          <DailyLimitDialog user={user} update={update} variant="outline" className="size-11" />
          <ResetPassword user={user} isSelf={isSelf} reset={reset} variant="outline" className="size-11" />
        </div>
      </div>
    </li>
  );
}

export function UsersPage() {
  const me = useMe();
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [password, setPassword] = useState<string | null>(null);
  const users = useQuery({
    queryKey: queryKeys.users.page(query, page),
    queryFn: () => api<Page<AdminUser>>(`/users?${new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE), ...(query ? { q: query } : {}) })}`),
    placeholderData: (previous) => previous,
  });
  const total = users.data?.total ?? 0;

  return (
    <main className="relative min-w-0 flex-1">
      <div className="mx-auto grid w-full max-w-6xl grid-cols-[minmax(0,1fr)] gap-5 p-4 sm:p-6">
        <AdminTabs current="/admin/users" />
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="flex items-baseline gap-2">
              <h1 className="text-xl font-semibold tracking-tight">Users</h1>
              {users.data && (
                <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground tabular-nums">
                  {users.data.total}
                </span>
              )}
            </div>
            <p className="text-sm text-muted-foreground">Accounts, groups, roles and LLM usage. Turn an account off to block its sign-in.</p>
          </div>
          <CreateUserDialog onCreated={setPassword} />
        </div>
        <form role="search" className="relative w-full sm:w-72" onSubmit={(e) => { e.preventDefault(); setQuery(search.trim()); setPage(1); }}>
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label="Search name or email" placeholder="Search name or email" value={search}
            onChange={(e) => setSearch(e.target.value)} className="bg-card pl-8" />
        </form>
        {users.error && <QueryError error={users.error} retry={() => void users.refetch()} />}
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-3 lg:hidden">
          {users.data?.items.map((user) => (
            <UserCard key={user.id} user={user} isSelf={user.id === me.data?.user.id} onPassword={setPassword} />
          ))}
        </ul>
        <div className="hidden rounded-xl border bg-card shadow-xs lg:block [&_td:first-child]:pl-4 [&_td:last-child]:pr-4 [&_th:first-child]:pl-4">
        <Table className="table-fixed">
          <colgroup>
            <col /><col className="w-[16%]" /><col className="w-[12%]" />
            <col className="w-[14%]" /><col className="w-[17%]" /><col className="w-28" />
          </colgroup>
          <TableHeader className="sticky top-12 z-10 bg-muted shadow-[inset_0_-1px_0_var(--color-border)] [&_th]:font-semibold">
            <TableRow>
              <TableHead>User</TableHead>
              <TableHead>Group</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Can sign in</TableHead>
              <TableHead>Cost today</TableHead>
              <TableHead><span className="sr-only">Actions</span></TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {users.data?.items.map((user) => (
              <UserRow key={user.id} user={user} isSelf={user.id === me.data?.user.id} onPassword={setPassword} />
            ))}
          </TableBody>
        </Table>
        </div>
        {total > PAGE_SIZE && (
          <div className="flex items-center justify-end gap-2 text-sm text-muted-foreground">
            <span className="tabular-nums">{(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}</span>
            <Button size="sm" variant="outline" disabled={page <= 1 || users.isFetching} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button size="sm" variant="outline" disabled={page * PAGE_SIZE >= total || users.isFetching} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        )}
      </div>
      <PasswordDialog password={password} onClose={() => setPassword(null)} />
    </main>
  );
}
