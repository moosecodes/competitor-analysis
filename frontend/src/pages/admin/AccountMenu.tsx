import { useEffect, useRef } from "react";
import { NavLink, useLocation } from "react-router";
import { User } from "../../components/icons";
import { SECTIONS, sectionPath, type Data } from "./sections";

/**
 * The admin's account menu: their own account first, then the admin panel's sections as a
 * submenu. A sticky sidebar on wide screens, a scrolling row of tabs on narrow ones. Only
 * admins see it (everyone else's account page has no menu). `data`: the counts, when loaded.
 */
export function AccountMenu({ data }: { data: Data | null }) {
  const tabs = useRef<HTMLUListElement>(null);
  const { pathname } = useLocation();
  const loaded = data !== null; // the counts widen the tabs, so measure again once they're in
  useEffect(() => {
    const active = tabs.current?.querySelector<HTMLElement>('[aria-current="page"]');
    const row = tabs.current?.parentElement;
    if (!active || !row) return;
    // Only the tab row scrolls, sideways, and only as far as needed to show the whole tab.
    const margin = 16;
    const start = active.offsetLeft - margin;
    const end = active.offsetLeft + active.offsetWidth + margin - row.clientWidth;
    const left = row.scrollLeft > start ? start : row.scrollLeft < end ? end : row.scrollLeft;
    if (left !== row.scrollLeft) row.scrollTo?.({ left: Math.max(0, left), behavior: "smooth" });
  }, [pathname, loaded]);
  const link = (wide: boolean, nested = false) =>
    ({ isActive }: { isActive: boolean }) =>
      `flex items-center gap-2.5 rounded-lg text-sm transition ${
        wide ? `${nested ? "py-1.5 pl-6 pr-3" : "px-3 py-2"}` : "shrink-0 whitespace-nowrap px-3 py-1.5"
      } ${isActive ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2/60 hover:text-ink"}`;
  const sections = (wide: boolean) =>
    SECTIONS.map((s) => {
      const Icon = s.icon;
      const n = data && s.count ? s.count(data) : null;
      return (
        <li key={s.id}>
          <NavLink to={sectionPath(s.id)} end className={link(wide, true)}>
            <Icon width={15} height={15} />
            <span className={wide ? "flex-1" : ""}>{s.label}</span>
            {n !== null && <span className="tabular text-xs text-ink-3">{n}</span>}
          </NavLink>
        </li>
      );
    });
  const account = (wide: boolean) => (
    <li>
      <NavLink to="/account" end className={link(wide)}>
        <User width={15} height={15} />
        <span className={wide ? "flex-1" : ""}>Account</span>
      </NavLink>
    </li>
  );
  return (
    <>
      <nav aria-label="Account and admin" className="relative -mx-4 mb-6 overflow-x-auto px-4 lg:hidden">
        <ul ref={tabs} className="flex w-max min-w-full gap-1 border-b border-line pb-2">
          {account(false)}
          {sections(false)}
        </ul>
      </nav>
      <nav aria-label="Account and admin" className="hidden lg:block">
        <ul className="sticky top-24 space-y-0.5">
          {account(true)}
          <li>
            <p className="eyebrow mt-4 px-3 pb-1 text-[0.68rem]">Admin</p>
            <ul aria-label="Admin sections" className="space-y-0.5">
              {sections(true)}
            </ul>
          </li>
        </ul>
      </nav>
    </>
  );
}
