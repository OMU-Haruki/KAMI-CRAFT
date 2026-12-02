import { useCallback, useSyncExternalStore } from "react";
import type { Lang } from "./i18n";

const KEY = "kamicraft-lang";
const listeners = new Set<() => void>();

function read(): Lang {
  try {
    const v = localStorage.getItem(KEY);
    return v === "en" ? "en" : "ja"; // Japanese first
  } catch {
    return "ja";
  }
}

/** Language preference kept in localStorage; renders Japanese on the server. */
export function useLang(): [Lang, (l: Lang) => void] {
  const lang = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    read,
    () => "ja" as Lang,
  );
  const set = useCallback((l: Lang) => {
    try {
      localStorage.setItem(KEY, l);
    } catch {
      /* storage unavailable: preference lasts for this page view only */
    }
    document.documentElement.lang = l;
    listeners.forEach((fn) => fn());
  }, []);
  return [lang, set];
}
