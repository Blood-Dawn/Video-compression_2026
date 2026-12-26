import { useEffect, useState } from "react";
import { supabase } from "../lib/supabase";
import Card from "./ui/Card";
import Button from "./ui/Button";

// Settings section that turns authenticator app login (TOTP) on and off.
export default function TwoFactorCard() {
  const [factor, setFactor] = useState(null); // the verified one, if any
  const [setup, setSetup] = useState(null); // { id, qr, secret } while enrolling
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  async function load() {
    const { data, error } = await supabase.auth.mfa.listFactors();
    if (error) setError(error.message);
    else setFactor(data.totp[0] || null);
    setLoading(false);
    return data;
  }

  useEffect(() => {
    load();
  }, []);

  // Runs one action with the button disabled and its error shown.
  async function run(action) {
    setBusy(true);
    setError("");
    const { error } = await action();
    setBusy(false);
    if (error) setError(error.message);
    return !error;
  }

  async function start() {
    await run(async () => {
      // A setup abandoned halfway leaves an unverified factor that would
      // block a new one with the same name.
      const data = await load();
      for (const f of data?.all || []) {
        if (f.status !== "verified") await supabase.auth.mfa.unenroll({ factorId: f.id });
      }
      const result = await supabase.auth.mfa.enroll({ factorType: "totp" });
      if (!result.error) {
        const { id, totp } = result.data;
        setSetup({ id, qr: totp.qr_code, secret: totp.secret });
      }
      return result;
    });
  }

  async function confirm(e) {
    e.preventDefault();
    const ok = await run(() =>
      supabase.auth.mfa.challengeAndVerify({ factorId: setup.id, code: code.trim() }),
    );
    if (!ok) return;
    setSetup(null);
    setCode("");
    load();
  }

  async function remove() {
    if (!window.confirm("Turn off two-factor login?")) return;
    const ok = await run(() => supabase.auth.mfa.unenroll({ factorId: factor.id }));
    if (!ok) return;
    await supabase.auth.refreshSession();
    load();
  }

  return (
    <div>
      <h1 className="mb-1 text-lg font-semibold text-slate-900">Two-factor login</h1>
      <p className="mb-4 text-sm text-slate-500">
        Ask for a code from an authenticator app after your password.
      </p>
      <Card className="p-4">
        {loading ? (
          <p className="text-sm text-slate-500">Loading…</p>
        ) : setup ? (
          <form onSubmit={confirm} className="space-y-3">
            <p className="text-sm text-slate-700">
              Scan this with your authenticator app, then enter the code it shows.
            </p>
            <img src={setup.qr} alt="QR code for your authenticator app" className="h-40 w-40" />
            <p className="text-sm text-slate-500">
              Or type this key: <code className="break-all">{setup.secret}</code>
            </p>
            <label htmlFor="mfa-setup-code" className="block text-sm font-medium text-slate-700">
              Code
            </label>
            <input
              id="mfa-setup-code"
              inputMode="numeric"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-500 focus:outline-none"
            />
            <div>
              <Button type="submit" disabled={busy}>
                Turn on
              </Button>
            </div>
          </form>
        ) : factor ? (
          <div className="flex items-center justify-between">
            <p className="text-sm text-slate-700">Two-factor login is on.</p>
            <Button variant="danger" disabled={busy} onClick={remove}>
              Turn off
            </Button>
          </div>
        ) : (
          <Button disabled={busy} onClick={start}>
            Set up
          </Button>
        )}
        {error && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {error}
          </p>
        )}
      </Card>
    </div>
  );
}
