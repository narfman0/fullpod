import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { Admin } from "./Admin";
import { Health } from "./Health";
import { quietApi } from "./test/api";
import type { HealthView } from "./types";

vi.mock("./api");

beforeEach(() => quietApi(api));

// Only what the Now section reads: the reports list under it is the point.
const HEALTH = {
  alerts: [],
  version: null,
  engine: { state: "ready", pid: 1, uptime_s: 10, restarts: 0, heap: null, pin: null, games: null, games_known: null, orphans: 0 },
  disk: { low: false, free_bytes: 1 << 30, total_bytes: 2 << 30 },
  errors_10m: 0,
  usage: { today_usd: null, by_provider: null },
  games: [],
  notices: [],
  recent_errors: [],
} as unknown as HealthView;

// Admin's lists are null until their first response (#85): no "· 0" count and no
// "none" line before the server said so.
describe("Admin lists before their first response", () => {
  it("says loading, then the empty lines and counts", async () => {
    const first = render(<Admin onClose={() => {}} />);
    expect(screen.getByRole("heading", { name: "People" })).toBeInTheDocument();
    expect(screen.queryByText(/^None\. When someone/)).not.toBeInTheDocument();
    expect(screen.getAllByRole("status").length).toBeGreaterThanOrEqual(2); // pending links, people

    vi.mocked(api.admin.flags).mockResolvedValue([]);
    vi.mocked(api.admin.pending).mockResolvedValue({ links: [], sender: "" });
    vi.mocked(api.admin.users).mockResolvedValue([]);
    first.unmount();
    render(<Admin onClose={() => {}} />);
    expect(await screen.findByText(/^None\. When someone/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "People · 0" })).toBeInTheDocument();
  });
});

describe("Health's report list before its first response", () => {
  it("says loading under the heading, then Nothing open with the count", async () => {
    vi.mocked(api.admin.health).mockResolvedValue(HEALTH);
    const first = render(<Health />);
    expect(await screen.findByRole("heading", { name: "Problem reports" })).toBeInTheDocument();
    expect(screen.queryByText(/Nothing open/)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");

    // Metrics stay out: the reports list renders on its own answer.
    vi.mocked(api.admin.reports).mockResolvedValue([]);
    first.unmount();
    render(<Health />);
    expect(await screen.findByText(/Nothing open/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Problem reports · 0" })).toBeInTheDocument();
  });
});

// The server sends a couriered link as a path when it has no public URL
// (#121): the page copies it against its own address, never another host.
describe("Pending sign-in links", () => {
  it("copies a path link against this page's own address, and a whole one as is", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const ts = Date.now() / 1000;
    vi.mocked(api.admin.pending).mockResolvedValue({
      links: [
        { email: "a@example.com", link: "/auth/verify?token=abc", ts },
        { email: "b@example.com", link: "https://pod.example/auth/verify?token=def", ts },
      ],
      sender: "paste",
    });
    render(<Admin onClose={() => {}} />);
    const buttons = await screen.findAllByRole("button", { name: "copy link" });
    buttons[0].click();
    buttons[1].click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledTimes(2));
    expect(writeText.mock.calls[0][0]).toBe(`${window.location.origin}/auth/verify?token=abc`);
    expect(writeText.mock.calls[1][0]).toBe("https://pod.example/auth/verify?token=def");
  });
});
