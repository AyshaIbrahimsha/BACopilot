"use client";

import { EventType, type AuthenticationResult } from "@azure/msal-browser";
import { MsalProvider } from "@azure/msal-react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import { AUTH_DISABLED, API_SCOPE, getMsal } from "@/lib/auth";

function AuthGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(AUTH_DISABLED);

  useEffect(() => {
    if (AUTH_DISABLED) return;
    const msal = getMsal();
    msal
      .initialize()
      .then(() => msal.handleRedirectPromise())
      .then((result: AuthenticationResult | null) => {
        if (result?.account) msal.setActiveAccount(result.account);
        const account = msal.getActiveAccount() ?? msal.getAllAccounts()[0];
        if (!account) return msal.loginRedirect({ scopes: [API_SCOPE] });
        msal.setActiveAccount(account);
        msal.addEventCallback((event) => {
          if (event.eventType === EventType.LOGIN_SUCCESS && event.payload && "account" in event.payload) {
            msal.setActiveAccount((event.payload as AuthenticationResult).account);
          }
        });
        setReady(true);
      })
      .catch((err) => console.error("Sign-in failed", err));
  }, []);

  if (!ready) {
    return <div className="flex h-screen items-center justify-center text-slate-500">Signing in with Microsoft…</div>;
  }
  return AUTH_DISABLED ? <>{children}</> : <MsalProvider instance={getMsal()}>{children}</MsalProvider>;
}

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: false } },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <AuthGate>{children}</AuthGate>
    </QueryClientProvider>
  );
}
