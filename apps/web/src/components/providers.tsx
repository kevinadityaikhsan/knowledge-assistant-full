"use client";

import { ThemeProvider } from "next-themes";

import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AuthProvider } from "@/lib/auth";

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <AuthProvider>
        <TooltipProvider>{children}</TooltipProvider>
        {/* On phones, toasts rise above the question box. */}
        <Toaster richColors mobileOffset={{ bottom: 76 }} />
      </AuthProvider>
    </ThemeProvider>
  );
}
