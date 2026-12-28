import type { Metadata } from "next";
import { Geist_Mono } from "next/font/google";
import { ThemeSync } from "@/components/theme-sync";
import "@cloudscape-design/global-styles/index.css";
import "./globals.css";

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Meeting Recorder",
  description: "AI-powered meeting transcription, diarization, and summarization",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistMono.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* Applies the saved light or dark mode before first paint
            (see the file). A blocking script on purpose: deferring it is
            exactly the white flash it exists to prevent. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="/theme-init.js" />
      </head>
      <body suppressHydrationWarning>
        <ThemeSync />
        {children}
      </body>
    </html>
  );
}
