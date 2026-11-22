import { AdminOnly } from "@/components/admin/admin-only";

export default function Layout({ children }: { children: React.ReactNode }) {
  return <AdminOnly>{children}</AdminOnly>;
}
