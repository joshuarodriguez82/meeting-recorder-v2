"use client";

import type { ReactNode } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Icon from "@cloudscape-design/components/icon";
import SideNavigation, {
  type SideNavigationProps,
} from "@cloudscape-design/components/side-navigation";
import { formatBytes } from "@/lib/api";
import { NAV_GROUPS, NAV_SUPPORT, TODAY, type NavView } from "@/lib/nav";
import { counted } from "@/lib/table-prefs";

export interface StorageUse {
  total_bytes: number;
  session_count: number;
  wav_count: number;
}

export function SideNav({
  active, collapsed, todayEnabled, unprocessed, status, storage, version, onNavigate,
}: {
  active: string;
  /** Icons only. */
  collapsed: boolean;
  todayEnabled: boolean;
  unprocessed: number;
  /** Above the items: what the app is working on. */
  status: ReactNode;
  storage: StorageUse | null;
  version: string;
  onNavigate: (id: string) => void;
}) {
  const waiting = `${unprocessed} ${unprocessed === 1 ? "meeting" : "meetings"} waiting to be processed`;
  const link = (v: NavView): SideNavigationProps.Link => {
    const counted = v.id === "sessions" && unprocessed > 0;
    return {
      type: "link",
      text: v.label,
      href: `#${v.id}`,
      // Collapsed, `info` is not drawn, so the count goes on the icon.
      icon: counted && collapsed
        ? (
          <span className="nav-count" title={waiting}>
            <Icon name={v.icon} /><span>{unprocessed}</span>
          </span>
        )
        : <Icon name={v.icon} />,
      info: counted
        ? <span title={waiting}><Badge color="blue">{unprocessed}</Badge></span>
        : undefined,
    };
  };

  const groups = NAV_GROUPS.map((g) => ({
    ...g, views: g.title === null && todayEnabled ? [TODAY, ...g.views] : g.views,
  }));
  const items: SideNavigationProps.Item[] = groups.flatMap((g): SideNavigationProps.Item[] => {
    const links = g.views.map(link);
    // Collapsed, a group's items are not drawn at all; loose ones are.
    return g.title && !collapsed
      ? [{ type: "section-group", title: g.title, items: links }]
      : links;
  });
  items.push({ type: "divider" }, ...NAV_SUPPORT.map(link));

  return (
    <>
      {/* The menu draws `itemsControl` only when it is open. */}
      {collapsed && status && (
        <Box padding={{ top: "xs" }} textAlign="center">{status}</Box>
      )}
      <SideNavigation
        activeHref={`#${active}`}
        collapsed={collapsed}
        items={items}
        itemsControl={status || undefined}
        onFollow={(e) => {
          e.preventDefault();
          onNavigate(e.detail.href.slice(1));
        }}
      />
      {!collapsed && (storage || version) && (
        <Box variant="small" padding={{ horizontal: "xl", bottom: "l" }} display="block">
          {storage && (
            <div>
              {formatBytes(storage.total_bytes)} of recordings,{" "}
              {counted(storage.wav_count, ["audio file", "audio files"])}
            </div>
          )}
          {version && <div>Version {version}</div>}
        </Box>
      )}
    </>
  );
}
