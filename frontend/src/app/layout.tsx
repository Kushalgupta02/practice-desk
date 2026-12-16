import type { Metadata } from "next";
import "./globals.css";
import { AuthProvider } from "@/lib/auth";
import { AppShell } from "@/components/AppShell";

export const metadata: Metadata = {
  title: "Practice Desk — Document Intelligence for Accountants",
  description: "Multi-tenant accounting document extraction, OCR, hybrid retrieval, and evidence-backed Q&A",
};

export const dynamic = "force-dynamic";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL || "";
  return (
    <html lang="en">
      <head>{apiBase ? <meta name="pd-api-base" content={apiBase} /> : null}</head>
      <body>
        <AuthProvider>
          <AppShell>{children}</AppShell>
        </AuthProvider>
      </body>
    </html>
  );
}
