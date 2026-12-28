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
  const link = (v: NavView): SideNavigationProps.Link => ({
    type: "link",
    text: v.label,
    href: `#${v.id}`,
    icon: <Icon name={v.icon} />,
    info: v.id === "sessions" && unprocessed > 0
      ? (
        <span title={`${unprocessed} ${unprocessed === 1 ? "meeting" : "meetings"} waiting to be processed`}>
          <Badge color="blue">{unprocessed}</Badge>
        </span>
      )
      : undefined,
  });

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
              {formatBytes(storage.total_bytes)} used by {storage.session_count} meetings
              {" "}({storage.wav_count} with audio)
            </div>
          )}
          {version && <div>Version {version}</div>}
        </Box>
      )}
    </>
  );
}
