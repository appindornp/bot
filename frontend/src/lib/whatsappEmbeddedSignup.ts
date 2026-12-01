// WhatsApp Cloud API's "Embedded Signup" — unlike Facebook/Instagram's
// plain OAuth redirect (see oauthPopup.ts), this is a Facebook JS SDK flow:
// FB.login() opens Meta's own popup, and the result arrives from TWO
// independent, uncoordinated sources that have to be combined by hand:
//   1. FB.login's callback — gives an OAuth `code`.
//   2. A window `message` event Meta's popup posts separately — gives the
//      `waba_id`/`phone_number_id` the popup just created/linked.
// Neither carries the other's half, so the promise below waits for both
// before resolving.

declare global {
  interface Window {
    FB?: {
      init: (params: { appId: string; autoLogAppEvents: boolean; xfbml: boolean; version: string }) => void;
      login: (
        callback: (response: { authResponse?: { code?: string } }) => void,
        params: Record<string, unknown>,
      ) => void;
    };
    fbAsyncInit?: () => void;
  }
}

let sdkLoadPromise: Promise<void> | null = null;

function loadFacebookSdk(appId: string, graphApiVersion: string): Promise<void> {
  if (sdkLoadPromise) return sdkLoadPromise;

  sdkLoadPromise = new Promise((resolve, reject) => {
    if (window.FB) {
      resolve();
      return;
    }
    window.fbAsyncInit = () => {
      window.FB!.init({ appId, autoLogAppEvents: true, xfbml: false, version: graphApiVersion });
      resolve();
    };
    const existing = document.getElementById("facebook-jssdk");
    if (existing) return; // fbAsyncInit above will still fire once it loads
    const script = document.createElement("script");
    script.id = "facebook-jssdk";
    script.src = "https://connect.facebook.net/en_US/sdk.js";
    script.onerror = () => reject(new Error("Couldn't load Facebook's SDK. Check your connection and try again."));
    document.body.appendChild(script);
  });

  return sdkLoadPromise;
}

export interface EmbeddedSignupResult {
  code: string;
  wabaId: string;
  // Can be missing when an existing WhatsApp Business app number is
  // connected — the backend then looks it up from the WABA.
  phoneNumberId: string | null;
  // True when the business connected the number it already uses in the
  // WhatsApp Business app ("coexistence"): the app keeps working on the
  // phone, and the number must NOT be re-registered on our side.
  coexistence: boolean;
}

export async function startWhatsAppEmbeddedSignup(
  appId: string,
  configId: string,
  graphApiVersion: string,
): Promise<EmbeddedSignupResult> {
  await loadFacebookSdk(appId, graphApiVersion);

  return new Promise((resolve, reject) => {
    let code: string | null = null;
    let wabaId: string | null = null;
    let phoneNumberId: string | null = null;
    let coexistence = false;
    let finished = false;
    let settled = false;

    function maybeResolve() {
      if (!settled && code && finished && wabaId) {
        settled = true;
        cleanup();
        resolve({ code, wabaId, phoneNumberId, coexistence });
      }
    }

    function fail(message: string) {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error(message));
    }

    function handleMessage(event: MessageEvent) {
      // Meta posts this from facebook.com regardless of which region/domain
      // variant served the popup — checking the origin's host, not exact
      // string equality, so www vs web (or a future subdomain) doesn't
      // silently break this.
      try {
        if (!new URL(event.origin).hostname.endsWith("facebook.com")) return;
      } catch {
        return;
      }
      let data: { type?: string; event?: string; data?: { phone_number_id?: string; waba_id?: string } };
      try {
        data = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
      } catch {
        return;
      }
      if (data?.type !== "WA_EMBEDDED_SIGNUP") return;

      if (data.event === "FINISH" || data.event === "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING") {
        finished = true;
        coexistence = data.event === "FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING";
        wabaId = data.data?.waba_id ?? null;
        phoneNumberId = data.data?.phone_number_id ?? null;
        if (!wabaId) {
          fail("Meta didn't return the WhatsApp account. Please try again.");
          return;
        }
        maybeResolve();
      } else if (data.event === "CANCEL") {
        fail("WhatsApp connection cancelled.");
      } else if (data.event === "ERROR") {
        fail("Meta reported an error during setup. Please try again.");
      }
    }

    function cleanup() {
      window.removeEventListener("message", handleMessage);
    }

    window.addEventListener("message", handleMessage);

    window.FB!.login(
      (response) => {
        if (!response.authResponse?.code) {
          fail("WhatsApp connection was closed before finishing.");
          return;
        }
        code = response.authResponse.code;
        maybeResolve();
      },
      {
        config_id: configId,
        response_type: "code",
        override_default_response_type: true,
        // featureType lets businesses connect the number they already use
        // in the WhatsApp Business app (Meta "coexistence"), alongside the
        // usual new-number path.
        extras: { setup: {}, featureType: "whatsapp_business_app_onboarding", sessionInfoVersion: "3" },
      },
    );

    // FB.login's own popup-closed handling already covers most abandonment
    // cases via the callback above, but guard against the popup vanishing
    // without either side ever firing (e.g. a hard browser-level block).
    setTimeout(() => fail("WhatsApp connection timed out. Please try again."), 5 * 60 * 1000);
  });
}
