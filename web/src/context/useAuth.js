// src/context/useAuth.js: the auth context object and its hook. Kept apart from
// AuthContext.jsx so that file only exports a component (fast refresh).
import { createContext, useContext } from "react";

export const AuthContext = createContext(null);

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
