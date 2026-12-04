"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { ErrorNotice, Loading } from "@/components/States";
import { authMode } from "@/lib/api";
import { visibleNav } from "@/lib/navigation";
import { useSession } from "@/lib/session";

const PUBLIC_PATHS = new Set(["/login"]);

export function AppShell({ children }: { children: React.ReactNode }) {
  const { state, signOut, refresh } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);
  // Customer confirmation links (/confirm/...) never need, or show, a staff session.
  const isPublic = PUBLIC_PATHS.has(pathname) || pathname.startsWith("/confirm/");

  useEffect(() => {
    if (state.status === "signed-out" && !isPublic) router.replace("/login");
  }, [state.status, isPublic, router]);

  if (isPublic) return <>{children}</>;
  if (state.status === "loading" || state.status === "signed-out") {
    return (
      <main className="centered">
        <Loading label="Checking your session…" />
      </main>
    );
  }
  if (state.status === "error") {
    return (
      <main className="centered">
        <ErrorNotice error={state.error} onRetry={() => void refresh()} />
      </main>
    );
  }

  const { me } = state;
  const nav = visibleNav(me.permissions);

  return (
    <div className="shell">
      <header className="topbar">
        <button
          type="button"
          className="menu-toggle"
          aria-expanded={menuOpen}
          aria-controls="sidebar"
          onClick={() => setMenuOpen((open) => !open)}
        >
          <span aria-hidden="true">☰</span>
          <span className="sr-only">Toggle navigation</span>
        </button>
        <Link href="/" className="brand" onClick={() => setMenuOpen(false)}>
          GBO-IP
        </Link>
        {authMode() === "dev" ? <span className="badge badge-warn">Development sign-in</span> : null}
        <div className="topbar-user">
          <span className="user-name">{me.full_name}</span>
          <button
            type="button"
            className="btn btn-link"
            onClick={() => {
              signOut();
              router.replace("/login");
            }}
          >
            Sign out
          </button>
        </div>
      </header>

      <nav id="sidebar" className={`sidebar ${menuOpen ? "open" : ""}`} aria-label="Modules">
        <ul>
          <li>
            <Link href="/" className={pathname === "/" ? "active" : ""} onClick={() => setMenuOpen(false)}>
              Home
            </Link>
          </li>
          {nav.map((item) => (
            <li key={item.key}>
              <Link
                href={item.href}
                className={pathname.startsWith(item.href) && !item.children?.length ? "active" : ""}
                onClick={() => setMenuOpen(false)}
              >
                {item.label}
                {!item.built ? <span className="pill">Phase {item.phase}</span> : null}
              </Link>
              {item.children?.length ? (
                <ul className="subnav">
                  {item.children.map((child) => (
                    <li key={child.href}>
                      <Link
                        href={child.href}
                        className={pathname.startsWith(child.href) ? "active" : ""}
                        onClick={() => setMenuOpen(false)}
                      >
                        {child.label}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      </nav>

      <main className="content">{children}</main>
    </div>
  );
}
