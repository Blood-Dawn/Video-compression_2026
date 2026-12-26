import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../context/useAuth";
import MfaChallenge from "../pages/MfaChallenge";

// Wrap any page that needs a signed-in user. Sends anonymous visitors to
// /login and remembers where they were headed.
export default function RequireAuth({ children }) {
  const { session, loading, mfaRequired } = useAuth();
  const location = useLocation();

  if (loading) return <div className="p-8 text-slate-500">Loading…</div>;
  if (!session) return <Navigate to="/login" state={{ from: location }} replace />;
  if (mfaRequired) return <MfaChallenge />;
  return children;
}
