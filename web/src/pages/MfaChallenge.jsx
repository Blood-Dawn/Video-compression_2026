import { useState } from "react";
import { supabase } from "../lib/supabase";
import { useAuth } from "../context/useAuth";
import Card from "../components/ui/Card";
import Button from "../components/ui/Button";

// Shown after the password, to users who turned two-factor login on. A
// correct code upgrades the session and RequireAuth shows the page.
export default function MfaChallenge() {
  const { signOut } = useAuth();
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(e) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const { data, error: listError } = await supabase.auth.mfa.listFactors();
    const factor = data?.totp?.[0];
    const result = factor
      ? await supabase.auth.mfa.challengeAndVerify({ factorId: factor.id, code: code.trim() })
      : { error: listError || { message: "No authenticator found. Sign in again." } };
    setBusy(false);
    if (result.error) setError(result.error.message);
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <Card className="w-full max-w-sm p-8">
        <h1 className="mb-1 text-xl font-semibold text-slate-900">Two-factor code</h1>
        <p className="mb-6 text-sm text-slate-500">
          Enter the 6 digit code from your authenticator app.
        </p>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="mfa-code" className="mb-1 block text-sm font-medium text-slate-700">
              Code
            </label>
            <input
              id="mfa-code"
              inputMode="numeric"
              autoComplete="one-time-code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
            />
          </div>
          {error && (
            <p role="alert" className="text-sm text-red-600">
              {error}
            </p>
          )}
          <Button type="submit" disabled={busy} className="w-full">
            {busy ? "Checking..." : "Continue"}
          </Button>
        </form>
        <Button variant="ghost" onClick={signOut} className="mt-3 w-full">
          Sign out
        </Button>
      </Card>
    </div>
  );
}
