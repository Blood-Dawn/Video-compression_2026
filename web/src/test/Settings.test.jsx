// Settings page error handling (S27-032, S27-033, S27-034).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

const db = vi.hoisted(() => ({ select: null, insert: null, del: null, update: null }));
const refreshProfile = vi.hoisted(() => vi.fn());

vi.mock("../lib/supabase", () => ({
  supabase: {
    auth: { mfa: { listFactors: () => Promise.resolve({ data: { totp: [], all: [] } }) } },
    from: () => ({
      select: () => ({ order: () => Promise.resolve(db.select()) }),
      insert: (row) => Promise.resolve(db.insert(row)),
      delete: () => ({ eq: (_col, id) => Promise.resolve(db.del(id)) }),
      update: () => ({ eq: () => Promise.resolve(db.update()) }),
    }),
  },
}));

vi.mock("../context/useAuth", () => ({
  useAuth: () => ({ user: { id: "u1" }, profile: { display_name: "Op" }, refreshProfile }),
}));

import Settings from "../pages/Settings";

const TOKEN = { id: "t1", label: "Garage PC", created_at: "2026-01-01", last_used_at: null };

async function renderSettings() {
  await act(async () => {
    render(<Settings />);
  });
}

beforeEach(() => {
  db.select = () => ({ data: [TOKEN], error: null });
  db.insert = () => ({ error: null });
  db.del = () => ({ error: null });
  db.update = () => ({ error: null });
  refreshProfile.mockClear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Settings", () => {
  it("shows a load error with Retry instead of the empty state", async () => {
    db.select = () => ({ data: null, error: { message: "JWT expired" } });
    await renderSettings();
    expect(screen.queryByText("No desktop apps connected yet.")).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("JWT expired");

    db.select = () => ({ data: [TOKEN], error: null });
    await act(async () => {
      fireEvent.click(screen.getByText("Retry"));
    });
    expect(screen.getByText("Garage PC")).toBeTruthy();
  });

  it("tells the user when a secret could not be created", async () => {
    db.insert = () => ({ error: { message: "permission denied" } });
    await renderSettings();
    await act(async () => {
      fireEvent.click(screen.getByText("Generate a new secret"));
    });
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("No secret was created");
    expect(alert.textContent).toContain("permission denied");
  });

  it("asks before revoking and does nothing when the user says no", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    db.del = vi.fn(() => ({ error: null }));
    await renderSettings();
    await act(async () => {
      fireEvent.click(screen.getByText("Revoke"));
    });
    expect(confirm).toHaveBeenCalledOnce();
    expect(confirm.mock.calls[0][0]).toContain("Garage PC");
    expect(confirm.mock.calls[0][0]).toContain("stops syncing");
    expect(db.del).not.toHaveBeenCalled();
  });

  it("shows the error when a revoke fails", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    db.del = () => ({ error: { message: "network down" } });
    await renderSettings();
    await act(async () => {
      fireEvent.click(screen.getByText("Revoke"));
    });
    expect(screen.getByRole("alert").textContent).toContain("was not revoked");
    expect(screen.getByText("Garage PC")).toBeTruthy();
  });

  it("refreshes the profile after a successful display name save", async () => {
    await renderSettings();
    await act(async () => {
      fireEvent.submit(screen.getByLabelText("Display name").closest("form"));
    });
    expect(screen.getByText("Saved.")).toBeTruthy();
    expect(refreshProfile).toHaveBeenCalledOnce();
  });

  it("does not refresh the profile when the save fails", async () => {
    db.update = () => ({ error: { message: "denied" } });
    await renderSettings();
    await act(async () => {
      fireEvent.submit(screen.getByLabelText("Display name").closest("form"));
    });
    expect(screen.getByText("denied")).toBeTruthy();
    expect(refreshProfile).not.toHaveBeenCalled();
  });
});
