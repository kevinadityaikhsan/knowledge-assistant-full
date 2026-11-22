"use client";

import { Eye, EyeOff } from "lucide-react";
import { useState } from "react";

import { Logo } from "@/components/brand";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/** The centred card used by the sign-in and password pages. */
export function AuthFrame({ title, description, children, footer }: {
  title: string;
  description: string;
  children: React.ReactNode;
  footer?: string;
}) {
  return (
    <main className="relative flex flex-1 items-center justify-center overflow-hidden p-6">
      <div aria-hidden
        className="pointer-events-none absolute inset-0 bg-[radial-gradient(56rem_28rem_at_50%_-8%,var(--accent),transparent)]" />
      <div className="relative grid w-full max-w-sm gap-6">
        <div className="flex flex-col items-center gap-3 text-center">
          <Logo className="size-10 rounded-xl [&_svg]:size-5" />
          <div className="grid gap-1">
            <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
            <p className="text-sm text-balance text-muted-foreground">{description}</p>
          </div>
        </div>
        <div className="rounded-xl border bg-card p-6 shadow-sm">{children}</div>
        {footer && <p className="text-center text-xs text-balance text-muted-foreground">{footer}</p>}
      </div>
    </main>
  );
}

export function PasswordInput({ className, ...props }: React.ComponentProps<typeof Input>) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <Input {...props} type={visible ? "text" : "password"} className={cn("pr-10", className)} />
      <button type="button" onClick={() => setVisible(!visible)} aria-pressed={visible}
        aria-label={visible ? "Hide password" : "Show password"}
        className="absolute top-1/2 right-1 flex size-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none">
        {visible ? <EyeOff aria-hidden className="size-4" /> : <Eye aria-hidden className="size-4" />}
      </button>
    </div>
  );
}
