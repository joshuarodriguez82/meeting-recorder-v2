import { useEffect, useState } from "react";
import { api } from "@/lib/api";

/**
 * Makes the address of a meeting's audio or pictures, or null until the
 * backend's own address is known: its port is picked at start-up. The
 * token rides in the address because media elements send no headers.
 */
export function useMediaUrl(): ((path: string) => string) | null {
  const [base, setBase] = useState<{ url: string; auth: string } | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([api.getBaseUrl(), api.authQuery()])
      .then(([url, auth]) => { if (live) setBase({ url, auth }); })
      .catch(() => {});
    return () => { live = false; };
  }, []);
  return base && ((path) => `${base.url}${path}${base.auth}`);
}
