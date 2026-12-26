// src/context/AuthContext.jsx: signed-in user + their profile (role),
// available everywhere via useAuth() (src/context/useAuth.js). Loads the profiles row once a
// session exists, and keeps both in sync with Supabase's own auth state
// changes (sign-in, sign-out, token refresh).
import { useEffect, useRef, useState } from "react";
import { supabase } from "../lib/supabase";
import { needsSecondFactor } from "../lib/mfa";
import { AuthContext } from "./useAuth";

export function AuthProvider({ children }) {
  const [session, setSession] = useState(null);
  const [profile, setProfile] = useState(null);
  const [loading, setLoading] = useState(true);
  const loadedKey = useRef(undefined);

  // Passing the two-factor check counts as a new sign-in: the profile is not
  // readable before it.
  const keyFor = (session) =>
    session?.user ? `${session.user.id}:${needsSecondFactor(session)}` : null;

  async function loadProfile(userId) {
    if (!userId) {
      setProfile(null);
      return;
    }
    const { data, error } = await supabase
      .from("profiles")
      .select("id, display_name, role, created_at")
      .eq("id", userId)
      .single();
    if (error) {
      // A brand-new user's profile row is created by a database trigger
      // (see supabase/schema.sql) right after sign-up; if this races it,
      // leave the profile empty rather than showing an error.
      setProfile(null);
      return;
    }
    setProfile(data);
  }

  useEffect(() => {
    supabase.auth.getSession().then(async ({ data: { session } }) => {
      setSession(session);
      loadedKey.current = keyFor(session);
      await loadProfile(session?.user?.id);
      setLoading(false);
    });

    // Supabase also fires this for token refreshes and tab focus. Those
    // keep the same user, so they must not touch loading: RequireAuth
    // shows a spinner while loading, which unmounts the page and loses its
    // state (the one time secret on Settings, half typed fields). Only a
    // change of user reloads the profile.
    const { data: listener } = supabase.auth.onAuthStateChange(async (_event, session) => {
      setSession(session);
      const key = keyFor(session);
      if (key === loadedKey.current) return;
      loadedKey.current = key;
      setLoading(true);
      await loadProfile(session?.user?.id);
      setLoading(false);
    });

    return () => listener.subscription.unsubscribe();
  }, []);

  const value = {
    session,
    user: session?.user ?? null,
    profile,
    role: profile?.role ?? null,
    loading,
    mfaRequired: needsSecondFactor(session),
    signOut: () => supabase.auth.signOut(),
    // Re-read the profile after the user changes it (display name, own role).
    refreshProfile: () => loadProfile(session?.user?.id),
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
