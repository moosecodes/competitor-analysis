import { Navigate, useLocation } from "react-router";

/** /admin/… from before the panel moved into the account page: the same place, at its new address. */
export function OldAdmin() {
  const { pathname, search } = useLocation();
  return <Navigate to={`/account${pathname}${search}`} replace />;
}
