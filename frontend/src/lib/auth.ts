import { type Configuration, PublicClientApplication, InteractionRequiredAuthError } from "@azure/msal-browser";

export const AUTH_DISABLED = process.env.NEXT_PUBLIC_AUTH_DISABLED === "true";
export const API_SCOPE = process.env.NEXT_PUBLIC_API_SCOPE ?? "";

export const msalConfig: Configuration = {
  auth: {
    clientId: process.env.NEXT_PUBLIC_ENTRA_CLIENT_ID ?? "",
    authority: `https://login.microsoftonline.com/${process.env.NEXT_PUBLIC_ENTRA_TENANT_ID ?? "common"}`,
    redirectUri: typeof window !== "undefined" ? window.location.origin : undefined,
    postLogoutRedirectUri: typeof window !== "undefined" ? window.location.origin : undefined,
  },
  cache: {
    // sessionStorage: tokens do not outlive the tab (bank security policy).
    cacheLocation: "sessionStorage",
  },
};

let instance: PublicClientApplication | null = null;

export function getMsal(): PublicClientApplication {
  if (!instance) instance = new PublicClientApplication(msalConfig);
  return instance;
}

/** Access token for the BA Copilot API; silent first, redirect when interaction is required. */
export async function getAccessToken(): Promise<string | null> {
  if (AUTH_DISABLED) return null;
  const msal = getMsal();
  const account = msal.getActiveAccount() ?? msal.getAllAccounts()[0];
  if (!account) {
    await msal.loginRedirect({ scopes: [API_SCOPE] });
    return null;
  }
  try {
    const result = await msal.acquireTokenSilent({ scopes: [API_SCOPE], account });
    return result.accessToken;
  } catch (err) {
    if (err instanceof InteractionRequiredAuthError) {
      await msal.acquireTokenRedirect({ scopes: [API_SCOPE], account });
      return null;
    }
    throw err;
  }
}
