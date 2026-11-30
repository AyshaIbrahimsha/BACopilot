"use client";

import clsx from "clsx";
import { ExternalLink, FolderKanban, LayoutDashboard, Menu } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { AvenzaWordmark, PoweredByAvenza, ProductWordmark } from "./brand";
import { ThemeSwitch } from "./theme";
import { API_URL } from "@/lib/api";

const SidebarContext = createContext<{ open: boolean; toggle: () => void }>({ open: true, toggle: () => {} });
export const useSidebar = () => useContext(SidebarContext);

export function SidebarProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(true);
  // Narrow windows (split screen, tablets) start with the menu folded; ☰ still opens it.
  useEffect(() => {
    const narrow = window.matchMedia("(max-width: 1023px)");
    setOpen(!narrow.matches);
    const onChange = (e: MediaQueryListEvent) => setOpen(!e.matches);
    narrow.addEventListener("change", onChange);
    return () => narrow.removeEventListener("change", onChange);
  }, []);
  return <SidebarContext.Provider value={{ open, toggle: () => setOpen((o) => !o) }}>{children}</SidebarContext.Provider>;
}

const apiDocs = (() => {
  try {
    return `${new URL(API_URL).origin}/docs`;
  } catch {
    return "http://localhost:8000/docs";
  }
})();

export function AppHeader() {
  const { toggle } = useSidebar();
  const pathname = usePathname();
  const { projectId } = useParams<{ projectId?: string }>();

  const nav = [
    { href: "/", label: "Projects", icon: FolderKanban, active: pathname === "/" },
    ...(projectId
      ? [{ href: `/projects/${projectId}`, label: "Workspace", icon: LayoutDashboard, active: pathname.startsWith("/projects/") }]
      : []),
  ];

  return (
    <header className="sticky top-0 z-30 border-b-2 border-accent bg-header">
      <div className="flex h-[92px] items-center gap-3 px-3 sm:gap-6 sm:px-5">
        <button
          onClick={toggle}
          aria-label="Toggle navigation"
          className="rounded-md p-2 text-fg hover:bg-panel-2"
        >
          <Menu className="h-7 w-7" strokeWidth={2.2} />
        </button>
        <Link href="/" className="shrink-0">
          <ProductWordmark />
        </Link>
        <div className="hidden shrink-0 pl-6 md:block">
          <PoweredByAvenza />
        </div>
        <span className="flex items-center gap-1.5 md:hidden">
          <span className="text-xs text-muted">by</span>
          <AvenzaWordmark className="text-[20px]" />
        </span>

        <nav className="ml-4 hidden overflow-hidden rounded-full border border-line-strong lg:flex">
          {nav.map(({ href, label, icon: Icon, active }) => (
            <Link
              key={href}
              href={href}
              className={clsx(
                "flex items-center gap-2 px-5 py-2.5 text-[17px] transition",
                active ? "bg-accent font-bold text-white" : "text-muted hover:text-fg",
              )}
            >
              <Icon className="h-4 w-4" /> {label}
            </Link>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-3">
          <ThemeSwitch />
          <a
            href={apiDocs}
            target="_blank"
            rel="noreferrer"
            className="flex items-center gap-2 whitespace-nowrap rounded-full border border-line-strong px-4 py-2 text-[15px] text-fg hover:bg-panel-2"
          >
            <span className="hidden sm:inline">API docs</span> <ExternalLink className="h-3.5 w-3.5" />
          </a>
        </div>
      </div>
    </header>
  );
}
