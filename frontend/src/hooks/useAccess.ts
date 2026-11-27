import { createContext, useContext } from "react";
import type { Role } from "../api/types";

export interface AccessInfo {
  /** An access code is configured: show the sign-out button. */
  required: boolean;
  role: Role | null;
  logout: () => Promise<void>;
}

export const AccessContext = createContext<AccessInfo>({ required: false, role: null, logout: async () => {} });

/** Who is signed in, as resolved by AccessGate. */
export function useAccess(): AccessInfo {
  return useContext(AccessContext);
}
