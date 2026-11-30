"use client";

import clsx from "clsx";
import type { LucideIcon } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { useSidebar } from "./AppHeader";
import { CountPill } from "./ui";

/** Secondary band under the header: one active pill + muted context items (Retrofit Studio layout). */
export function Band({ pill, children }: { pill: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex min-h-[62px] items-center gap-6 overflow-x-auto border-b border-line bg-band px-5 py-3">
      <span className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-accent/70 bg-accent/10 px-5 py-2 text-[16px] font-bold text-accent">
        ◆ {pill}
        <span className="h-2 w-2 rounded-full bg-emerald-400" />
      </span>
      {children}
    </div>
  );
}

/** Page frame: optional left menu + content column. The menu follows the header's ☰ toggle. */
export function Workspace({ sidebar, children }: { sidebar: ReactNode; children: ReactNode }) {
  const { open } = useSidebar();
  return (
    <div className="flex min-h-[calc(100vh-156px)]">
      {open && <aside className="w-[300px] shrink-0 border-r border-line bg-canvas">{sidebar}</aside>}
      <div className="min-w-0 flex-1 px-4 py-6 sm:px-8">{children}</div>
    </div>
  );
}

export function SideHeader({ title, caption }: { title: string; caption: string }) {
  return (
    <div className="flex items-center gap-4 border-b border-line px-6 py-5">
      <span className="text-2xl text-accent">❖</span>
      <div>
        <div className="font-display text-[19px] font-extrabold">{title}</div>
        <div className="text-xs uppercase tracking-[0.15em] text-muted">{caption}</div>
      </div>
    </div>
  );
}

export function SideSection({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="p-3">
      {label && <div className="px-4 pb-2 pt-1 text-[11px] font-bold uppercase tracking-[0.15em] text-subtle">{label}</div>}
      <nav className="space-y-1">{children}</nav>
    </div>
  );
}

type ItemProps = {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  active?: boolean;
  count?: number;
  href?: string;
  onClick?: () => void;
};

export function SideItem({ icon: Icon, title, subtitle, active, count, href, onClick }: ItemProps) {
  const body = (
    <>
      <Icon className={clsx("h-5 w-5 shrink-0", active ? "text-accent" : "text-fg")} />
      <span className="min-w-0 flex-1 text-left">
        <span className={clsx("block truncate font-display text-[18px] font-bold", active ? "text-accent" : "text-fg")}>
          {title}
        </span>
        {subtitle && <span className="block truncate text-[14px] text-muted">{subtitle}</span>}
      </span>
      {count != null && count > 0 && <CountPill value={count} />}
    </>
  );
  const cls = clsx(
    "flex w-full items-center gap-4 rounded-xl px-4 py-3.5 transition",
    active ? "bg-panel-2" : "hover:bg-panel",
  );
  return href ? (
    <Link href={href} className={cls}>
      {body}
    </Link>
  ) : (
    <button type="button" onClick={onClick} className={cls}>
      {body}
    </button>
  );
}
