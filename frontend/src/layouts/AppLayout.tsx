import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "@/features/auth/AuthProvider";
import { usePrefs } from "@/i18n/I18nProvider";
import type { MessageKey } from "@/i18n/messages";
import { Button, Logo, cx } from "@/components/ui";

interface NavItem {
  to: string;
  label: MessageKey;
  icon: string;
  ready: boolean;
}

// Items marked ready=false belong to later milestones and are shown disabled.
const NAV: NavItem[] = [
  { to: "/", label: "nav.dashboard", icon: "M3 12l9-9 9 9M5 10v10h14V10", ready: true },
  { to: "/documents", label: "nav.documents", icon: "M7 3h7l5 5v13H7zM14 3v5h5", ready: true },
  { to: "/search", label: "nav.search", icon: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM21 21l-4.3-4.3", ready: true },
  { to: "/collections", label: "nav.collections", icon: "M3 7h18M3 12h18M3 17h18", ready: false },
  { to: "/chat", label: "nav.chat", icon: "M4 5h16v11H8l-4 4z", ready: true },
  { to: "/comparisons", label: "nav.comparisons", icon: "M8 4v16M16 4v16M4 8h4M16 16h4", ready: true },
  { to: "/translations", label: "nav.translations", icon: "M4 5h8M8 3v2M6 5c0 4 3 7 6 8M10 5c0 4-3 7-6 8M13 20l4-9 4 9M14.5 17h5", ready: true },
  { to: "/extractions", label: "nav.extractions", icon: "M4 4h16v4H4zM4 12h7M4 16h7M4 20h7M14 12h6v8h-6z", ready: true },
  { to: "/reports", label: "nav.reports", icon: "M6 3h12v18H6zM9 8h6M9 12h6M9 16h3", ready: true },
];

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-4.5 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={d} />
    </svg>
  );
}

export function AppLayout() {
  const { user, logout } = useAuth();
  const { t } = usePrefs();
  const [open, setOpen] = useState(false);

  const linkClass = ({ isActive }: { isActive: boolean }) =>
    cx(
      "flex items-center gap-3 whitespace-nowrap rounded-lg px-3 py-2 text-sm",
      isActive
        ? "bg-brand-50 font-medium text-brand-800 dark:bg-brand-800/20 dark:text-brand-100"
        : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800",
    );

  const sidebar = (
    <nav aria-label="Main" className="flex h-full flex-col gap-1 p-3">
      {NAV.map((item) =>
        item.ready ? (
          <NavLink key={item.to} to={item.to} end={item.to === "/"} className={linkClass} onClick={() => setOpen(false)}>
            <Icon d={item.icon} />
            {t(item.label)}
          </NavLink>
        ) : (
          <span
            key={item.to}
            aria-disabled="true"
            title={t("nav.soon")}
            className="flex cursor-not-allowed items-center gap-3 whitespace-nowrap rounded-lg px-3 py-2 text-sm text-slate-400 dark:text-slate-600"
          >
            <Icon d={item.icon} />
            {t(item.label)}
            <span className="ms-auto whitespace-nowrap rounded bg-slate-100 px-1.5 text-[10px] uppercase tracking-wide dark:bg-slate-800">
              {t("nav.soon")}
            </span>
          </span>
        ),
      )}
      <div className="mt-auto flex flex-col gap-1 border-t border-slate-200 pt-3 dark:border-slate-800">
        {user?.role === "admin" && (
          <NavLink to="/admin" className={linkClass} onClick={() => setOpen(false)}>
            <Icon d="M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z" />
            {t("nav.admin")}
          </NavLink>
        )}
        <NavLink to="/settings" className={linkClass} onClick={() => setOpen(false)}>
          <Icon d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 12l2-1-2-4-2 .5-1.5-1.5L15 4h-4l-.5 2L9 7.5 7 7 5 11l2 1-2 1 2 4 2-.5 1.5 1.5.5 2h4l.5-2 1.5-1.5 2 .5 2-4z" />
          {t("nav.settings")}
        </NavLink>
      </div>
    </nav>
  );

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex h-14 items-center gap-3 border-b border-slate-200 px-4 dark:border-slate-800">
        <button
          className="rounded-md p-1.5 hover:bg-slate-100 md:hidden dark:hover:bg-slate-800"
          onClick={() => setOpen((o) => !o)}
          aria-label="Menu"
          aria-expanded={open}
        >
          <Icon d="M4 6h16M4 12h16M4 18h16" />
        </button>
        <Logo />
        <div className="ms-auto flex items-center gap-3">
          <span className="hidden text-sm text-slate-500 sm:inline">{user?.email}</span>
          <Button variant="ghost" onClick={() => logout()}>
            {t("nav.signout")}
          </Button>
        </div>
      </header>
      <div className="flex flex-1">
        <aside
          className={cx(
            "w-60 shrink-0 border-e border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-950",
            open ? "fixed inset-y-14 start-0 z-20 block" : "hidden md:block",
          )}
        >
          {sidebar}
        </aside>
        <main className="min-w-0 flex-1 bg-slate-50 p-4 sm:p-8 dark:bg-slate-950">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
