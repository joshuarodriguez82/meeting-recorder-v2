"use client";

import { useSyncExternalStore } from "react";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import Tiles from "@cloudscape-design/components/tiles";
import { loadTheme, saveTheme, subscribeTheme, type ThemeMode } from "@/lib/theme";

/** Applied as you choose, and remembered on this computer. */
export function AppearanceTab() {
  const mode = useSyncExternalStore(
    subscribeTheme, () => loadTheme().mode, () => "light" as const);
  return (
    <Container
      header={(
        <Header
          variant="h2"
          description="Changes apply straight away and are remembered on this computer."
        >
          Appearance
        </Header>
      )}
    >
      <Tiles
        ariaLabel="Appearance"
        value={mode}
        onChange={({ detail }) => saveTheme({ mode: detail.value as ThemeMode })}
        items={[
          { value: "light", label: "Light" },
          { value: "dark", label: "Dark" },
          { value: "system", label: "Same as the computer" },
        ]}
      />
    </Container>
  );
}
