"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { AuthFrame, PasswordInput } from "@/components/auth-frame";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth, useMe } from "@/lib/auth";

export default function LoginPage() {
  const { status, login } = useAuth();
  const me = useMe();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // The account decides where a signed-in session goes: a temporary password is changed first.
  useEffect(() => {
    if (status === "signed-in" && me.data) router.replace(me.data.user.must_change_password ? "/change-password" : "/chat");
  }, [status, me.data, router]);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(email, password);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Login failed.");
      setSubmitting(false);
    }
  }

  // A signed-in session whose account can't load stays here, with the reason.
  const failure = error ?? (status === "signed-in" ? me.error?.message ?? null : null);
  const busy = submitting && !failure;

  return (
    <AuthFrame
      title="Sign in to Knowledge Assistant"
      description="Ask about company policies and procedures. Answers grounded in documents cite their source and page."
      footer="Accounts are created by an admin. Ask yours if you can't sign in."
    >
      <form onSubmit={submit} className="grid gap-4">
        <div className="grid gap-2">
          <Label htmlFor="email">Email</Label>
          <Input id="email" type="email" autoComplete="username" required autoFocus value={email}
            onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="grid gap-2">
          <Label htmlFor="password">Password</Label>
          <PasswordInput id="password" autoComplete="current-password" required value={password}
            onChange={(e) => setPassword(e.target.value)} />
        </div>
        {failure && (
          <Alert variant="destructive">
            <AlertDescription>{failure}</AlertDescription>
          </Alert>
        )}
        <Button type="submit" size="lg" disabled={busy} className="w-full">
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </AuthFrame>
  );
}
