import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AuthProvider } from "@/lib/auth";
import "./globals.css";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "ClearLedger — Financial Reconciliation & Controls",
  description:
    "Process and reconcile purchase orders, goods receipts, invoices, and bank settlements with built-in accounting controls.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  const env = process.env;
  const runtimeApiUrl = (
    env["API_PUBLIC_URL"] ||
    env["NEXT_PUBLIC_API_URL"] ||
    "http://localhost:20800"
  ).replace(/\/$/, "");
  const runtimeGrafanaUrl =
    env["GRAFANA_PUBLIC_URL"] ||
    env["NEXT_PUBLIC_GRAFANA_URL"] ||
    (runtimeApiUrl.startsWith("https://")
      ? `${runtimeApiUrl}/grafana/`
      : "http://localhost:20301");
  const configScript = `window.__CLEARLEDGER_CONFIG__=${JSON.stringify({
    apiUrl: runtimeApiUrl,
    grafanaUrl: runtimeGrafanaUrl,
  }).replace(/</g, "\\u003c")};`;

  return (
    <html lang="en">
      <head>
        <script dangerouslySetInnerHTML={{ __html: configScript }} />
      </head>
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
