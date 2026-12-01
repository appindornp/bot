import { API_URL } from "@/lib/api";

export interface OAuthPopupResult {
  success: boolean;
  connected: number;
  error: string;
}

/**
 * The popup's callback page is served by our backend, but not always from
 * API_URL's own origin — Instagram's OAuth provider refuses a `localhost`
 * redirect_uri, so that flow's callback is configured to a public tunnel
 * URL (see backend .env's INSTAGRAM_OAUTH_REDIRECT_URI) while Facebook's
 * stays on API_URL directly. `event.origin` on the received postMessage
 * reflects wherever the popup actually loaded from, so hardcoding API_URL's
 * origin here silently drops Instagram's message (it never matches) and
 * the popup gets treated as "closed before finishing" even though the
 * connection succeeded server-side. Pulling `redirect_uri` back out of the
 * authorize URL we were given tells us the real origin to expect.
 */
function expectedOriginFor(authorizeUrl: string): string {
  try {
    const redirectUri = new URL(authorizeUrl).searchParams.get("redirect_uri");
    if (redirectUri) return new URL(redirectUri).origin;
  } catch {
    // fall through to the API_URL default below
  }
  return new URL(API_URL).origin;
}

/**
 * Opens an OAuth URL in a small popup window instead of navigating the
 * whole page away. The backend's callback (main.py's _oauth_popup_response)
 * posts the result back via window.postMessage and closes itself; this
 * resolves once that happens, or rejects if the user closes the popup
 * first or the browser blocks it.
 */
export function openOAuthPopup(url: string): Promise<OAuthPopupResult> {
  return new Promise((resolve, reject) => {
    const width = 600;
    const height = 700;
    const left = window.screenX + (window.outerWidth - width) / 2;
    const top = window.screenY + (window.outerHeight - height) / 2;
    const popup = window.open(url, "oauth_popup", `width=${width},height=${height},left=${left},top=${top}`);

    if (!popup) {
      reject(new Error("Popup was blocked. Please allow popups for this site and try again."));
      return;
    }

    const expectedOrigin = expectedOriginFor(url);
    let settled = false;
    let closedGraceTimer: ReturnType<typeof setTimeout> | null = null;

    function finish(fn: () => void) {
      if (settled) return;
      settled = true;
      cleanup();
      fn();
    }

    function handleMessage(event: MessageEvent) {
      if (event.origin !== expectedOrigin) return;
      if (event.data?.source !== "oauth_popup") return;
      finish(() => resolve({ success: event.data.success, connected: event.data.connected, error: event.data.error }));
    }

    function cleanup() {
      window.removeEventListener("message", handleMessage);
      clearInterval(pollClosed);
      if (closedGraceTimer) clearTimeout(closedGraceTimer);
    }

    window.addEventListener("message", handleMessage);

    // The popup calls postMessage() then window.close() back-to-back — the
    // message can still be in flight when this poll notices popup.closed.
    // Give it a brief grace period instead of instantly treating that as a
    // user-cancelled close; handleMessage's `settled` guard means whichever
    // resolves first wins, and the other becomes a no-op.
    const pollClosed = setInterval(() => {
      if (popup.closed && !closedGraceTimer) {
        closedGraceTimer = setTimeout(() => {
          finish(() => reject(new Error("Window was closed before finishing.")));
        }, 700);
      }
    }, 300);
  });
}
