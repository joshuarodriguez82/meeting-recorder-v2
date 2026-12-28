import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { normalizeName } from "@/lib/client-admin";

export interface ClientConfig {
  export_folder: string;
  knowledge_folder?: string;
  display_name?: string;
}

const RETRY_MS = 5000;

/**
 * What is set up for each client. A client without meetings is known only
 * from here, so failing to read it must be said: a short list, or none at
 * all, would look as if clients had been deleted. It is asked again until
 * it answers, as a cloud drive may still be downloading the file.
 */
export function useClientConfigs() {
  const [configs, setConfigs] = useState<Record<string, ClientConfig> | null>(null);
  const [failed, setFailed] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setConfigs(await api.getClientConfigs());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => {
    let gone = false;
    api.getClientConfigs()
      .then((c) => { if (!gone) setConfigs(c); })
      .catch(() => { if (!gone) setFailed(true); });
    return () => { gone = true; };
  }, []);
  useEffect(() => {
    if (!failed) return;
    const t = setInterval(() => void refresh(), RETRY_MS);
    return () => clearInterval(t);
  }, [failed, refresh]);

  const of = (client: string): ClientConfig =>
    configs?.[normalizeName(client)] ?? { export_folder: "", knowledge_folder: "" };
  /** What was just saved for one client. */
  const change = (client: string, changes: Partial<ClientConfig>) => setConfigs((all) => {
    const key = normalizeName(client);
    return { ...all, [key]: { export_folder: "", ...all?.[key], ...changes } };
  });
  return { configs, failed, refresh, of, change };
}
