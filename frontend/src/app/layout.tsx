import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./globals.css";

// Absolute URLs for social previews. Vercel sets VERCEL_PROJECT_PRODUCTION_URL automatically;
// NEXT_PUBLIC_SITE_URL overrides it (for a custom domain).
const siteUrl =
  process.env.NEXT_PUBLIC_SITE_URL ??
  (process.env.VERCEL_PROJECT_PRODUCTION_URL ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}` : "http://localhost:3000");

const title = "RetryGuard — Agent reliability, under pressure";
const description =
  "Inject real-world failures into AI-agent workflows, compare rule-based and real-LLM recovery, and see the exact event where an invariant like “charge once” breaks.";

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl),
  title,
  description,
  applicationName: "RetryGuard",
  keywords: ["AI agents", "reliability", "fault injection", "LLM evaluation", "idempotency", "observability"],
  openGraph: {
    type: "website",
    title,
    description,
    siteName: "RetryGuard",
    url: "/",
  },
  twitter: { card: "summary_large_image", title, description },
};

export const viewport: Viewport = {
  themeColor: "#090d16",
  colorScheme: "dark",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
