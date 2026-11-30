import { createContext, useContext } from "react";
import type { Role, VisitorIdentity } from "../api/types";

export interface AccessInfo {
  /** Accounts are set up: show the sign-out button. */
  required: boolean;
  role: Role | null;
  /** The account signed in (the admin's too); null in an open app (no accounts set up). */
  identity: VisitorIdentity | null;
  logout: () => Promise<void>;
  /** Not signed in: a visitor reading one of the public sample (featured) reports. */
  preview: boolean;
  /** Finished reports are emailed as PDFs to the accounts that asked for them. */
  reportEmails?: boolean;
}

export const AccessContext = createContext<AccessInfo>({ required: false, role: null, identity: null, logout: async () => {}, preview: false });

/** Who is signed in, as resolved by AccessGate. */
export function useAccess(): AccessInfo {
  return useContext(AccessContext);
}
