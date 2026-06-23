// Detects whether the app is currently running inside Safe Exam Browser (SEB).
//
// SEB appends "SEB/<version>" to the user agent and (in 3.x) exposes a
// `window.SafeExamBrowser` JavaScript API. Either signal is good enough to
// decide whether to show the exam UI or the "open in SEB" gate. Neither is a
// security boundary on its own — the backend verifies the SEB request headers
// before launching a locked-down workspace.

export function isRunningInSeb(): boolean {
  if (typeof window === "undefined") return false
  const ua = window.navigator.userAgent || ""
  return ua.includes("SEB") || "SafeExamBrowser" in window
}

export function useSeb() {
  return { isSeb: isRunningInSeb() }
}
