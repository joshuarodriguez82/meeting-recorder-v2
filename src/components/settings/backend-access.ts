"use client";

import { useEffect, useState } from "react";

export interface BackendAccess { url: string; token: string }

const ADDRESS = (port: number) => `http://127.0.0.1:${port}`;

/** Where other programs reach this app, and the token they need. */
export function useBackendAccess(): BackendAccess {
  const [access, setAccess] = useState<BackendAccess>({ url: ADDRESS(17645), token: "" });
  useEffect(() => {
    let gone = false;
    void (async () => {
      let now = { url: ADDRESS(17645), token: "" };
      try {
        const { invoke, isTauri } = await import("@tauri-apps/api/core");
        if (isTauri()) {
          const [port, token] = await Promise.allSettled([
            invoke<number>("get_backend_port"), invoke<string>("get_backend_token"),
          ]);
          now = {
            url: port.status === "fulfilled" ? ADDRESS(port.value) : now.url,
            token: token.status === "fulfilled" ? token.value || "" : "",
          };
        } else {
          now.token = "(no token outside the app)";
        }
      } catch { /* keeps the usual port */ }
      if (!gone) setAccess(now);
    })();
    return () => { gone = true; };
  }, []);
  return access;
}
