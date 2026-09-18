"""Playmats (mats.py): how an account's preferences and a deck's commander
become the one mat a seat shows, and the account record's round trip."""

from fullpod_server.auth import UserStore
from fullpod_server.mats import MATS, auto_style, commander_key, dck_commanders, normalize_prefs, resolve, seat_mat
from fullpod_server.storage import SqliteStore


def test_commanders_come_from_the_sideboard_lines():
    dck = "NAME:x\n36 [C13:1] Island\nSB: 1 [C13:186] Derevi, Empyrial Tactician\nSB:1 Thrasios, Triton Hero\n"
    assert dck_commanders(dck) == ["Derevi, Empyrial Tactician", "Thrasios, Triton Hero"]
    # Partners are one key, whichever way the deck lists them.
    assert commander_key(["Thrasios, Triton Hero", "Tymna the Weaver"]) == commander_key(
        ["Tymna the Weaver", "Thrasios, Triton Hero"]
    )
    assert commander_key(["Krenko, Mob Boss"]) == "Krenko, Mob Boss"


def test_auto_style_follows_colour_identity():
    assert auto_style(["G"]) == "forest"
    assert auto_style(["U", "G"]) == "gold"
    assert auto_style([]) == "steel"
    assert auto_style(None) == "steel"
    assert {auto_style([c]) for c in "WUBRG"} <= set(MATS)


def test_normalize_fills_every_field_and_drops_junk():
    assert normalize_prefs(None) == {"default": None, "by_commander": {}, "share": True}
    prefs = normalize_prefs(
        {
            "default": {"style": "ocean", "art": 1},
            "by_commander": {"Krenko, Mob Boss": {"style": "no-such-mat"}, "": {"style": "ember"}, "x": "junk"},
            "share": 0,
        }
    )
    assert prefs == {
        "default": {"style": "ocean", "art": True},
        "by_commander": {"Krenko, Mob Boss": {"style": "auto", "art": False}},
        "share": False,
    }


def test_resolve_prefers_the_commander_override_then_the_default_then_auto():
    krenko = ["Krenko, Mob Boss"]
    # Nothing set: the colour identity picks the felt, no art.
    assert resolve(None, krenko, ["R"]) == {"style": "ember", "art": False}
    prefs = {
        "default": {"style": "slate", "art": True},
        "by_commander": {"Krenko, Mob Boss": {"style": "auto", "art": False}},
    }
    assert resolve(prefs, krenko, ["R"]) == {"style": "ember", "art": False}
    assert resolve(prefs, ["Yarok, the Desecrated"], ["U", "B", "G"]) == {"style": "slate", "art": True}
    # Art needs a commander to show.
    assert resolve(prefs, [], []) == {"style": "slate", "art": False}
    # Kept private: no mat on the seat at all.
    assert resolve({"default": {"style": "ocean"}, "share": False}, krenko, ["R"]) is None


def test_seat_mat_reads_the_identity_off_the_card_index():
    cards = {
        "Thrasios, Triton Hero": {"color_identity": ["G", "U"]},
        "Tymna the Weaver": {"color_identity": ["W", "B"]},
    }
    assert seat_mat(None, ["Thrasios, Triton Hero"], cards.get) == {"style": "gold", "art": False}
    assert seat_mat(None, ["Tymna the Weaver", "Thrasios, Triton Hero"], cards.get) == {"style": "gold", "art": False}
    assert seat_mat(None, ["Unknown"], cards.get) == {"style": "steel", "art": False}
    assert seat_mat(None, ["Tymna the Weaver"], None) == {"style": "steel", "art": False}


def test_user_store_keeps_normalized_prefs(tmp_path):
    users = UserStore(SqliteStore(tmp_path / "db.sqlite3"))
    u = users.upsert_by_email("pat@example.com")
    assert users.set_mats("nobody", {}) is None
    saved = users.set_mats(u["user_id"], {"default": {"style": "walnut", "art": True}, "share": False})
    assert saved["mats"] == {"default": {"style": "walnut", "art": True}, "by_commander": {}, "share": False}
    assert users.get(u["user_id"])["mats"] == saved["mats"]
