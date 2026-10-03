import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { AdSlot, PlansSection } from "./Plans";
import { quietApi } from "./test/api";
import type { Me, Plans } from "./types";

vi.mock("./api");

beforeEach(() => quietApi(api));

const sheet = (patreon: Plans["patreon"]): Plans => ({
  plans: [
    { id: "free", name: "Free", blurb: "The whole game.", perks: ["Unlimited games"], ads: true, monthly_credit_usd: 0, price_usd: null },
    { id: "supporter", name: "Supporter", blurb: "No ads.", perks: ["No ads"], ads: false, monthly_credit_usd: 1, price_usd: 4 },
    { id: "pro", name: "Pro", blurb: "AI opponents.", perks: ["More credit"], ads: false, monthly_credit_usd: 5, price_usd: 10 },
  ],
  estimates_usd: { game: 0.06 },
  patreon,
});

const me = (over: Partial<Me>): Me => ({ plan: "free", patreon: null, ads: false, ...over }) as Me;

// The plans sheet says what the server says (docs/plans.md): prices and
// credit from the catalog, the account's own plan marked, and the Patreon
// controls only where Patreon is set up.
describe("PlansSection", () => {
  it("marks the account's plan and offers the Patreon link", async () => {
    vi.mocked(api.getPlans).mockResolvedValue(sheet({ enabled: true, url: "https://www.patreon.com/fullpod" }));
    render(<PlansSection me={me({ plan: "free" })} />);
    expect(await screen.findByText("$4/month")).toBeTruthy();
    expect(screen.getByText("$5.00 credit each month")).toBeTruthy();
    expect(screen.getByText("Your plan").closest("li")?.textContent).toContain("Free");
    expect(screen.getByRole("button", { name: "Link Patreon" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Support on Patreon" }).getAttribute("href")).toBe("https://www.patreon.com/fullpod");
  });

  it("says what a linked pledge is worth, and what the callback said", async () => {
    vi.mocked(api.getPlans).mockResolvedValue(sheet({ enabled: true, url: "" }));
    const linked = { name: "Pat", status: "active_patron", cents: 1000, plan: "pro" as const, linked: 1, checked: 1 };
    render(<PlansSection me={me({ plan: "pro", patreon: linked })} outcome="linked" />);
    expect(await screen.findByText(/linked as Pat · your pledge is the pro plan/)).toBeTruthy();
    expect(screen.getByText(/Patreon linked\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Patreon" })).toBeNull();
    expect(screen.getByRole("button", { name: "Unlink" })).toBeTruthy();
  });

  it("has no Patreon controls on a server without Patreon", async () => {
    vi.mocked(api.getPlans).mockResolvedValue(sheet({ enabled: false, url: "" }));
    render(<PlansSection me={me({ plan: "supporter" })} />);
    expect(await screen.findByText(/the host sets plans by hand/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Link Patreon" })).toBeNull();
  });
});

describe("AdSlot", () => {
  it("is labelled as an ad and opens Plans", () => {
    const onPlans = vi.fn();
    render(<AdSlot onPlans={onPlans} />);
    expect(screen.getByLabelText("Advertisement").textContent).toContain("Ad");
    screen.getByRole("button", { name: "See plans" }).click();
    expect(onPlans).toHaveBeenCalled();
  });
});
