"use client";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useGroups } from "@/lib/catalogs";
import type { Role } from "@/lib/types";

export const ROLES: Record<Role, string> = { user: "User", admin: "Admin" };

export function GroupSelect({ value, onChange, label }: { value: string; onChange: (value: string) => void; label?: string }) {
  const groups = useGroups();
  const names = Object.fromEntries((groups.data ?? []).map(({ id, name }) => [id, name]));
  return (
    <Select value={value} onValueChange={(v) => v && onChange(v)} items={names}>
      <SelectTrigger className="w-full" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{(groups.data ?? []).map((s) => <SelectItem key={s.id} value={s.id}>{s.name}</SelectItem>)}</SelectContent>
    </Select>
  );
}

export function RoleSelect({ value, onChange, label }: { value: Role; onChange: (value: Role) => void; label?: string }) {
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
