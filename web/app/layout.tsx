import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Procurement agent",
  description: "Review the agent's bid drafts and supplier RFQs. Synthetic data only.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="h-full">
      <body className="min-h-full font-sans">{children}</body>
    </html>
  );
}
