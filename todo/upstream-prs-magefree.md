# Upstream PRs to magefree/mage

Investigated 2026-09-17; the sort is in `docs/engine-fork.md` "What could
go upstream". The blockable-attackers hint turned out not worth carrying
(the engine's next question already narrows attackers) and was dropped
from the fork instead. Next in order, none opened yet (say so): the six
`LinkedHashMap` swaps, the HumanPlayer response-window race with a Java 8
test, then a conversation about a per-game seed.
