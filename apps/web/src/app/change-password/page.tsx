"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { AuthFrame, PasswordInput } from "@/components/auth-frame";
import { QueryError } from "@/components/query-error";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { post } from "@/lib/api";
import { useAuth, useMe } from "@/lib/auth";
import { queryKeys } from "@/lib/query-keys";

const MIN_LENGTH = 8;

export default function ChangePasswordPage() {
  const { status } = useAuth();
  const me = useMe();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (status === "signed-out") router.replace("/login");
  }, [status, router]);

  // The first password change follows a sign-in with the temporary password, so it isn't asked again.
  const forced = me.data?.user.must_change_password ?? false;
  const mismatch = confirm.length > 0 && next !== confirm;
  const valid = next.length >= MIN_LENGTH && next === confirm && (forced || current.length > 0);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!valid) return;
    setSaving(true);
    setError(null);
    try {
      await post("/me/password", forced ? { new_password: next } : { current_password: current, new_password: next });
      await queryClient.invalidateQueries({ queryKey: queryKeys.me });
      toast.success(forced ? "Your password is set. Welcome!" : "Password changed.");
      router.replace("/chat");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The password couldn't be changed.");
    } finally {
      setSaving(false);
    }
  }

  if (!me.data) return (
    <AuthFrame title="Change password" description="Load your account to continue.">
      {me.error ? <QueryError error={me.error} retry={() => void me.refetch()} /> : <p role="status">Loading your account…</p>}
    </AuthFrame>
  );
  const firstName = me.data.user.name.split(" ")[0];

  return (
    <AuthFrame
      title={forced ? "Set your password" : "Change password"}
      description={forced
        ? `Welcome, ${firstName}. Replace the temporary password from your admin with one only you know.`
        : "Enter your current password, then choose a new one."}
    >
      <form onSubmit={submit} className="grid gap-4">
        {!forced && (
          <div className="grid gap-2">
            <Label htmlFor="current">Current password</Label>
            <PasswordInput id="current" autoComplete="current-password" required value={current}
              onChange={(e) => setCurrent(e.target.value)} />
          </div>
        )}
        <div className="grid gap-2">
          <Label htmlFor="new">New password</Label>
          <PasswordInput id="new" autoComplete="new-password" required minLength={MIN_LENGTH} maxLength={128}
            autoFocus={forced} aria-describedby="new-hint" value={next} onChange={(e) => setNext(e.target.value)} />
          <p id="new-hint" className="text-xs text-muted-foreground">At least {MIN_LENGTH} characters.</p>
        </div>
        <div className="grid gap-2">
          <Label htmlFor="confirm">Repeat new password</Label>
          <PasswordInput id="confirm" autoComplete="new-password" required value={confirm} aria-invalid={mismatch}
            aria-describedby={mismatch ? "confirm-error" : undefined} onChange={(e) => setConfirm(e.target.value)} />
          {mismatch && <p id="confirm-error" className="text-xs text-destructive">The passwords don&apos;t match.</p>}
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <div className="grid gap-2">
          <Button type="submit" size="lg" disabled={saving || !valid} className="w-full">
            {saving ? "Saving…" : forced ? "Set password and continue" : "Change password"}
          </Button>
          {!forced && (
            <Button type="button" variant="ghost" onClick={() => router.back()}>Cancel</Button>
          )}
        </div>
      </form>
    </AuthFrame>
  );
}
