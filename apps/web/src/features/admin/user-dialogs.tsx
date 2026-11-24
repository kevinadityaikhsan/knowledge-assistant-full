"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, Gauge, UserPlus } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { post } from "@/lib/api";
import type { Account, AdminUser, Role } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";
import type { useUserActions } from "@/features/admin/user-actions";
import { GroupSelect, RoleSelect } from "@/features/admin/user-fields";

/** Copies the password, or selects it for copying by hand where the clipboard is unavailable. */
export function copy(password: string, field: HTMLInputElement | null) {
  navigator.clipboard.writeText(password).then(
    () => toast.success("Copied."),
    () => {
      field?.select();
      toast.error("The password couldn't be copied. It is selected, so copy it from the field.");
    },
  );
}

/** Shows a temporary password once, since it can't be retrieved again. */
export function PasswordDialog({ password, onClose }: { password: string | null; onClose: () => void }) {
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

const AMOUNT = /^\d+(?:\.\d+)?$/;

/** A limit field's value for the API, null when empty and undefined when not an amount. */
function limitValue(text: string): number | null | undefined {
  const trimmed = text.trim();
  if (trimmed === "") return null;
  const amount = Number(trimmed);
  return AMOUNT.test(trimmed) && amount <= 1000 ? amount : undefined;
}

/** The daily cost limit input, where empty means the shared default. */
function LimitInput({ id, value, onChange }: { id: string; value: string; onChange: (value: string) => void }) {
  const invalid = limitValue(value) === undefined;
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>Daily cost limit (USD)</Label>
      <Input id={id} inputMode="decimal" autoComplete="off" placeholder="Shared default" value={value}
        aria-invalid={invalid} aria-describedby={`${id}-hint`} onChange={(e) => onChange(e.target.value)} />
      <p id={`${id}-hint`} className={invalid ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
        {invalid
          ? "Enter an amount from 0 to 1000, or leave it empty for the shared default."
          : "Answers stop for the day once the account’s LLM cost reaches it. Leave it empty for the shared default."}
      </p>
    </div>
  );
}

/** Sets a non-admin account's own daily cost limit. */
export function DailyLimitDialog({ user, update, className, variant }: {
  user: AdminUser;
  update: ReturnType<typeof useUserActions>["update"];
  className?: string;
  variant: "ghost" | "outline";
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  if (user.role === "admin") return null;
  const show = () => {
    setValue(user.daily_cost_limit_usd === null ? "" : String(user.daily_cost_limit_usd));
    setOpen(true);
  };
  const blocked = update.isPending || limitValue(value) === undefined;
  const save = () => {
    if (blocked) return;
    update.mutate({ daily_cost_limit_usd: limitValue(value) ?? null }, { onSuccess: () => setOpen(false) });
  };
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button size="icon" variant={variant} className={className} aria-label={`Daily cost limit for ${user.name}`}
        title="Daily cost limit" onClick={show}>
        <Gauge aria-hidden />
      </Button>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Daily cost limit</DialogTitle>
          <DialogDescription className="wrap-anywhere">For {user.name} ({user.email}).</DialogDescription>
        </DialogHeader>
        <form id={`limit-${user.id}`} onSubmit={(e) => { e.preventDefault(); save(); }}>
          <LimitInput id={`limit-${user.id}-value`} value={value} onChange={setValue} />
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
          <Button type="submit" form={`limit-${user.id}`} disabled={blocked}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const NEW_USER = { email: "", name: "", group_id: "default", role: "user" as Role, daily_cost_limit_usd: "" };

export function CreateUserDialog({ onCreated }: { onCreated: (password: string) => void }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(NEW_USER);
  const create = useMutation({
    mutationFn: () => post<{ user: Account; temporary_password: string }>("/users", {
      ...form,
      daily_cost_limit_usd: form.role === "admin" ? null : limitValue(form.daily_cost_limit_usd) ?? null,
    }),
    onSuccess: async ({ temporary_password }) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
      setOpen(false);
      setForm(NEW_USER);
      onCreated(temporary_password);
    },
    onError: (error) => toast.error(error.message),
  });
  const blocked = create.isPending || (form.role !== "admin" && limitValue(form.daily_cost_limit_usd) === undefined);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button onClick={() => setOpen(true)}><UserPlus /> New user</Button>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New user</DialogTitle>
          <DialogDescription>A temporary password is generated for the first login.</DialogDescription>
        </DialogHeader>
        <form id="create-user" className="grid gap-3" onSubmit={(e) => { e.preventDefault(); if (!blocked) create.mutate(); }}>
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
          {form.role === "admin"
            ? <p className="text-xs text-muted-foreground">Admins have no daily cost limit.</p>
            : <LimitInput id="new-limit" value={form.daily_cost_limit_usd}
                onChange={(daily_cost_limit_usd) => setForm({ ...form, daily_cost_limit_usd })} />}
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
          <Button type="submit" form="create-user"
            disabled={blocked}>Create</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
