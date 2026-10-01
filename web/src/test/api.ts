// `./api` is the one module a test mocks (docs/web-tests.md): the question is
// what a component renders, not what the network does. A test file says
// `vi.mock("./api")` (vitest replaces every export with a mock), calls
// `quietApi(api)` before each test, then gives the calls it cares about an
// answer with `vi.mocked(api.getPrecon).mockResolvedValue(…)`.
import { vi } from "vitest";

/** Every mocked function `./api` exports — and every method of its
 *  namespaces (`admin`, `reports`, `tables`, …) — answers with a promise
 *  that never settles: the component waits, as it would on a slow server,
 *  and nothing it does next depends on a value the test didn't choose. */
export function quietApi(mod: object): void {
  const never = () => new Promise<never>(() => {});
  for (const v of Object.values(mod)) {
    if (vi.isMockFunction(v)) v.mockImplementation(never);
    else if (v && typeof v === "object") for (const f of Object.values(v)) if (vi.isMockFunction(f)) f.mockImplementation(never);
  }
}
