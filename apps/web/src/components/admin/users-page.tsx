"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, KeyRound, Search, UserPlus } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { AdminTabs } from "@/components/admin/admin-tabs";
import { Avatar } from "@/components/brand";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { QueryError } from "@/components/query-error";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { api, patch, post } from "@/lib/api";
import { useGroups } from "@/lib/catalogs";
import { useMe } from "@/lib/auth";
import { formatUsd } from "@/lib/format";
import type { AdminUser, Page, Role, User } from "@/lib/types";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/query-keys";

const ROLES: Record<Role, string> = { user: "User", admin: "Admin" };
const PAGE_SIZE = 100;

function GroupSelect({ value, onChange, label }: { value: string; onChange: (value: string) => void; label?: string }) {
  const groups = useGroups();
  const names = Object.fromEntries((groups.data ?? []).map(({ id, name }) => [id, name]));
  return (
    <Select value={value} onValueChange={(v) => v && onChange(v)} items={names}>
      <SelectTrigger className="w-full" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{(groups.data ?? []).map((s) => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}</SelectContent>
    </Select>
  );
}

function RoleSelect({ value, onChange, label }: { value: Role; onChange: (value: Role) => void; label?: string }) {
  return (
    <Select value={value} onValueChange={(v) => v && onChange(v as Role)} items={ROLES}>
      <SelectTrigger className="w-full" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>
        <SelectItem value="user">User</SelectItem>
        <SelectItem value="admin">Admin</SelectItem>
      </SelectContent>
    </Select>
  );
}

/** Copies the password, or selects it for copying by hand where the clipboard is unavailable. */
function copy(password: string, field: HTMLInputElement | null) {
  navigator.clipboard.writeText(password).then(
    () => toast.success("Copied."),
    () => {
      field?.select();
      toast.error("The password couldn't be copied. It is selected, so copy it from the field.");
    },
  );
}

/** Shows a temporary password once; it can't be retrieved again. */
function PasswordDialog({ password, onClose }: { password: string | null; onClose: () => void }) {
  const field = useRef<HTMLInputElement>(null);
  return (
    <Dialog open={password !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Temporary password</DialogTitle>
          <DialogDescription>
            Share it with the user. It is shown only now; they must change it at their first login.
          </DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Input ref={field} readOnly aria-label="Temporary password" value={password ?? ""} className="font-mono" />
          <Button variant="outline" size="icon" aria-label="Copy"
            onClick={() => copy(password ?? "", field.current)}>
            <Copy />
          </Button>
        </div>
        <DialogFooter><Button onClick={onClose}>Done</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function CreateUserDialog({ onCreated }: { onCreated: (password: string) => void }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ email: "", name: "", group_id: "default", role: "user" as Role });
  const create = useMutation({
    mutationFn: () => post<{ user: User; temporary_password: string }>("/users", form),
    onSuccess: async ({ temporary_password }) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
      setOpen(false);
      setForm({ email: "", name: "", group_id: "default", role: "user" });
      onCreated(temporary_password);
    },
    onError: (error) => toast.error(error.message),
  });

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button onClick={() => setOpen(true)}><UserPlus /> New user</Button>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New user</DialogTitle>
          <DialogDescription>A temporary password is generated for the first login.</DialogDescription>
        </DialogHeader>
        <form id="create-user" className="grid gap-3" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <div className="grid gap-2">
            <Label htmlFor="new-email">Email</Label>
            <Input id="new-email" type="email" required value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="new-name">Name</Label>
            <Input id="new-name" required maxLength={100} value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-2">
              <Label>Group</Label>
              <GroupSelect label="Group" value={form.group_id} onChange={(group_id) => setForm({ ...form, group_id })} />
            </div>
            <div className="grid gap-2">
              <Label>Role</Label>
              <RoleSelect label="Role" value={form.role} onChange={(role) => setForm({ ...form, role })} />
            </div>
          </div>
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
          <Button type="submit" form="create-user" disabled={create.isPending}>Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

interface UserProps {
  user: AdminUser;
  isSelf: boolean;
  onPassword: (password: string) => void;
}

function useUserActions({ user, onPassword }: UserProps) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: Partial<Pick<AdminUser, "group_id" | "role" | "is_active">>) =>
      patch(`/users/${user.id}`, changes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.users.all }),
    onError: (error) => toast.error(error.message),
  });
  const reset = useMutation({
    mutationFn: () => post<{ temporary_password: string }>(`/users/${user.id}/reset-password`),
    onSuccess: ({ temporary_password }) => {
      onPassword(temporary_password);
      return queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
    },
    onError: (error) => toast.error(error.message),
  });
  return { update, reset };
}

/** Resets another account's password after a confirmation; admins change their own on the account page. */
function ResetPassword({ user, isSelf, reset, className, variant }: Pick<UserProps, "user" | "isSelf"> & Pick<ReturnType<typeof useUserActions>, "reset"> & {
  className?: string;
  variant: "ghost" | "outline";
}) {
  const [confirming, setConfirming] = useState(false);
  return (
    <>
      <Button size="icon" variant={variant} className={className} aria-label={`Reset password for ${user.name}`}
        title={isSelf ? "Change your own password on your account page" : "Reset password"}
        disabled={isSelf || reset.isPending} onClick={() => setConfirming(true)}>
        <KeyRound aria-hidden />
      </Button>
      <ConfirmDialog open={confirming} onOpenChange={setConfirming} title={`Reset ${user.name}'s password?`}
        description="Their sessions end, and they sign in with a temporary password that you share with them."
        confirmLabel="Reset password" pending={reset.isPending}
        onConfirm={() => reset.mutate(undefined, { onSettled: () => setConfirming(false) })} />
    </>
  );
}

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
      <TableCell className="text-sm">
        {formatUsd(user.usage_today.cost_usd)}
        <span className="block text-xs text-muted-foreground">total {formatUsd(user.usage_total.cost_usd)}</span>
      </TableCell>
      <TableCell>
        <ResetPassword user={user} isSelf={isSelf} reset={reset} variant="ghost" className="size-11" />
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
        <span>
          {formatUsd(user.usage_today.cost_usd)} today
          <span className="block text-xs text-muted-foreground">total {formatUsd(user.usage_total.cost_usd)}</span>
        </span>
        <ResetPassword user={user} isSelf={isSelf} reset={reset} variant="outline" className="size-11" />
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
            <col className="w-[14%]" /><col className="w-[17%]" /><col className="w-20" />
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
