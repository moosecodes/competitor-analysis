import { createContext, useContext } from "react";
import type { Role, VisitorIdentity } from "../api/types";

export interface AccessInfo {
  /** An access code is configured: show the sign-out button. */
  required: boolean;
  role: Role | null;
  /** Google account or guest, once the visitor chose; null for the admin and an open app. */
  identity: VisitorIdentity | null;
  logout: () => Promise<void>;
  /** No code yet: a visitor reading one of the public sample (featured) reports. */
  preview: boolean;
}

export const AccessContext = createContext<AccessInfo>({ required: false, role: null, identity: null, logout: async () => {}, preview: false });

/** Who is signed in, as resolved by AccessGate. */
export function useAccess(): AccessInfo {
  return useContext(AccessContext);
}
