import { AdminOnly } from "@/features/admin/admin-only";

export default function Layout({ children }: { children: React.ReactNode }) {
  return <AdminOnly>{children}</AdminOnly>;
}
