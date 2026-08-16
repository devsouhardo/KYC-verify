import { useSyncExternalStore, type ReactNode } from "react";
import { isSignedIn, subscribe } from "../../lib/auth";
import { journey } from "../../lib/journey";
import { SignIn } from "./SignIn";

/** Re-renders whenever sign-in state changes, so signing in or out swaps the
    dashboard and the sign-in screen without a reload. */
export function useSignedIn(): boolean {
  return useSyncExternalStore(subscribe, isSignedIn, () => false);
}

/** Every dashboard route sits behind this. Production requires an Identity
    Platform token; a local API is authed by the X-Dev-Customer identity from
    `?cust=` instead, which is the only thing that works against dev-local. */
export function Gate({ children }: { children: ReactNode }) {
  const signedIn = useSignedIn();
  if (signedIn || journey.devCustomer) return <>{children}</>;
  return <SignIn />;
}
