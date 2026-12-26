import type { Metadata } from "next";
import "@fontsource-variable/public-sans";
import "./globals.css";

export const metadata: Metadata = {
  title: "RetentionOps | Subscriber intelligence",
  description: "Traceable synthetic subscription risk, cohort outcomes and model status.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <noscript>Enable JavaScript to inspect the local synthetic publication.</noscript>
        {children}
      </body>
    </html>
  );
}
