// AuthContext must not flip `loading` for same-user auth events (S27-017).
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

const auth = vi.hoisted(() => ({ listener: null, profileCalls: 0 }));

vi.mock("../lib/supabase", () => ({
  supabase: {
    auth: {
      getSession: () => Promise.resolve({ data: { session: { user: { id: "u1" } } } }),
      onAuthStateChange: (cb) => {
        auth.listener = cb;
        return { data: { subscription: { unsubscribe() {} } } };
      },
      signOut: () => Promise.resolve(),
    },
    from: () => ({
      select: () => ({
        eq: (_col, id) => ({
          single: () => {
            auth.profileCalls += 1;
            return Promise.resolve({ data: { id, role: "operator" }, error: null });
          },
        }),
      }),
    }),
  },
}));

import { AuthProvider } from "../context/AuthContext";
import { useAuth } from "../context/useAuth";

const seen = [];
function Probe() {
  const { loading, user } = useAuth();
  seen.push(loading);
  return <div data-testid="state">{loading ? "loading" : `ready:${user?.id}`}</div>;
}

afterEach(cleanup);

describe("AuthProvider", () => {
  it("keeps the page mounted through a token refresh", async () => {
    await act(async () => {
      render(
        <AuthProvider>
          <Probe />
        </AuthProvider>,
      );
    });
    expect(screen.getByTestId("state").textContent).toBe("ready:u1");
    const callsBefore = auth.profileCalls;
    seen.length = 0;

    await act(async () => {
      await auth.listener("TOKEN_REFRESHED", { user: { id: "u1" } });
    });

    expect(seen).not.toContain(true);
    expect(auth.profileCalls).toBe(callsBefore);
    expect(screen.getByTestId("state").textContent).toBe("ready:u1");
  });

  it("reloads the profile when a different user signs in", async () => {
    await act(async () => {
      render(
        <AuthProvider>
          <Probe />
        </AuthProvider>,
      );
    });
    const callsBefore = auth.profileCalls;
    await act(async () => {
      await auth.listener("SIGNED_IN", { user: { id: "u2" } });
    });
    expect(auth.profileCalls).toBe(callsBefore + 1);
    expect(screen.getByTestId("state").textContent).toBe("ready:u2");
  });
});
