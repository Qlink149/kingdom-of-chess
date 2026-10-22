import { useEffect, useState } from "react";

const rawRoot = (process.env.REACT_APP_BACKEND_URL || "").replace(/\/$/, "");

/** Recordings are served by our API and need the login token. */
export function authedRecordingUrl(src) {
  if (!src || typeof src !== "string") return "";
  if (src.startsWith("/api/call-history/audio/")) return `${rawRoot}${src}`;
  if (src.includes("/api/call-history/audio/")) return src;
  return "";
}

export function useRecordingSrc(src) {
  const [playable, setPlayable] = useState("");

  useEffect(() => {
    const authed = authedRecordingUrl(src);
    if (!src) {
      setPlayable("");
      return undefined;
    }
    if (!authed) {
      setPlayable(src);
      return undefined;
    }
    let revoked = "";
    let cancelled = false;
    setPlayable("");
    (async () => {
      try {
        const token = localStorage.getItem("token");
        const response = await fetch(authed, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!response.ok || cancelled) return;
        const blob = await response.blob();
        if (cancelled) return;
        revoked = URL.createObjectURL(blob);
        setPlayable(revoked);
      } catch (error) {
        console.error("Failed to load recording", error);
      }
    })();
    return () => {
      cancelled = true;
      if (revoked) URL.revokeObjectURL(revoked);
    };
  }, [src]);

  return playable;
}
