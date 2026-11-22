"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, UserPlus } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { post } from "@/lib/api";
import type { Role, User } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";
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

/** Shows a temporary password once; it can't be retrieved again. */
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

export function CreateUserDialog({ onCreated }: { onCreated: (password: string) => void }) {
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
