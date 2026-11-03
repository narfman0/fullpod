import { describe, expect, it } from "vitest";
import { prettyContext } from "./DecisionPanel";

// Contexts as the engine sends them (report 9ab8d6751c, #90): phase, a slash,
// the step, then the active player.
describe("prettyContext", () => {
  it("names the combat step, not just the phase", () => {
    expect(prettyContext("T31 Combat/Declare Attackers (Mayael)", "You")).toBe("Declare attackers · Mayael's turn");
    expect(prettyContext("T31 Combat/Declare Blockers (Mayael)", "You")).toBe("Declare blockers · Mayael's turn");
    expect(prettyContext("T31 Combat/Combat Damage (Mayael)", "You")).toBe("Combat damage · Mayael's turn");
    expect(prettyContext("T31 Combat/End of Combat (You)", "You")).toBe("End of combat · your turn");
  });

  it("leaves a main phase as it was", () => {
    expect(prettyContext("T7 Precombat Main/Precombat Main (You)", "You")).toBe("Precombat main · your turn");
  });

  it("falls back to the phase when there is no step", () => {
    expect(prettyContext("T3 PRECOMBAT_MAIN (You-1a2b)", "You-1a2b")).toBe("Precombat main · your turn");
  });
});
