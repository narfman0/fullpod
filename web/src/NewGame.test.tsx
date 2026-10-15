import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "./api";
import { NewGame } from "./NewGame";
import { quietApi } from "./test/api";

vi.mock("./api");

beforeEach(() => quietApi(api));

// Opens on the opponents step: a seat already chosen skips the wizard's first two.
const openWizard = () => render(<NewGame initial={{ seat: { kind: "random" } }} onStart={async () => {}} onClose={() => {}} />);

// The bracket buttons and the precon picker say "loading" until the registry
// and the precon list came back, not "no reviewed deck … yet" (#85).
describe("NewGame before its lists arrive", () => {
  it("names the bracket buttons' wait, then the real absence", async () => {
    const first = openWizard();
    const b2 = screen.getByRole("button", { name: "B2" });
    expect(b2).toBeDisabled();
    expect(b2).toHaveAttribute("title", "Loading the reviewed decks…");

    vi.mocked(api.listAIDecks).mockResolvedValue([]);
    first.unmount();
    openWizard();
    await vi.waitFor(() => expect(screen.getByRole("button", { name: "B2" })).toHaveAttribute("title", "No reviewed deck at bracket 2 on this server yet"));
  });

  it("shows loading in the precon picker, then the no-match line once the list is empty", async () => {
    const first = openWizard();
    fireEvent.click(screen.getByRole("button", { name: "Precon…" }));
    expect(screen.getByRole("status")).toHaveTextContent("Loading precons…");
    expect(screen.queryByText("No precons match.")).not.toBeInTheDocument();

    vi.mocked(api.listPrecons).mockResolvedValue([]);
    first.unmount();
    openWizard();
    fireEvent.click(screen.getByRole("button", { name: "Precon…" }));
    expect(await screen.findByText("No precons match.")).toBeInTheDocument();
  });
});
