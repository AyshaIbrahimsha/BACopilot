import type { Metadata } from "next";
import { JetBrains_Mono, Nunito, Nunito_Sans } from "next/font/google";
import { AppHeader, SidebarProvider } from "@/components/AppHeader";
import { ThemeProvider } from "@/components/theme";
import { THEME_INIT_SCRIPT } from "@/lib/theme-script";
import { Providers } from "./providers";
import "./globals.css";

const heading = Nunito({ subsets: ["latin"], weight: ["700", "800", "900"], variable: "--font-heading" });
const body = Nunito_Sans({ subsets: ["latin"], variable: "--font-body" });
const code = JetBrains_Mono({ subsets: ["latin"], variable: "--font-code" });

export const metadata: Metadata = {
  title: "BA Copilot · avenza",
  description: "AI-powered Business Analyst Copilot for banking - powered by avenza",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // data-theme is set by the head script before React hydrates, hence suppressHydrationWarning.
    <html lang="en" data-theme="dark" suppressHydrationWarning className={`${heading.variable} ${body.variable} ${code.variable}`}>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <ThemeProvider>
          <Providers>
            <SidebarProvider>
              <AppHeader />
              <main>{children}</main>
            </SidebarProvider>
          </Providers>
        </ThemeProvider>
      </body>
    </html>
  );
}
