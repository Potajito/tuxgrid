import json
import os
from pathlib import Path
import tempfile
import unittest

from tuxgrid.profile import Command, Profile, ProfileStore, Readiness, Step, Wrapper, validate_profile


class ProfileTests(unittest.TestCase):
    def example(self):
        return Profile(
            name="Race",
            simulator=Command("game", ("with spaces", "$literal"), "/tmp", {"EMPTY": "", "REMOVE": None}),
            before=(Step("wheel", Command("wheel"), Readiness("path", "/tmp/wheel", 5), True, True, "/tmp/already"),),
            after=(Step("hud", Command("hud"), Readiness("delay", 0.5, 2), False),),
            wrappers=(Wrapper("outer", ("--",)), Wrapper("inner")),
            simulator_stop_on_end=True,
        )

    def test_round_trip_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profiles" / "profile.json"
            store = ProfileStore(path)
            profile = self.example()
            store.save(profile)
            self.assertEqual(profile, store.load())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            store.save(profile)
            self.assertEqual(profile, store.load())

    def test_invalid_or_future_data_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.json"
            store = ProfileStore(path)
            for original in ('{broken', '{"version":2,"profile":{}}',
                             '{"version":1,"version":2,"profile":{}}',
                             '{"version":1,"profile":{"name":"x","simulator":{"executable":"x"},"future":true}}'):
                path.write_text(original)
                with self.assertRaises((ValueError, json.JSONDecodeError)):
                    store.save(self.example())
                self.assertEqual(path.read_text(), original)

    def test_validation_rejects_unsafe_structure(self):
        for profile in (
            Profile("", Command("a")),
            Profile("x", Command("a", ("bad\0arg",))),
            Profile("x", Command("a", env={"A=B": "value"})),
            Profile("x", Command("a"), before=(Step("x", Command("b"), Readiness("delay", -1)),)),
            Profile("x", Command("a"), before=(Step("x", Command("b"), Readiness("path", "", 1)),)),
            Profile("x", Command("a"), before=(Step("x", Command("b"), Readiness("started", None, float('nan'))),)),
            Profile("x", Command("a"), simulator_stop_on_end=1),
        ):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                validate_profile(profile)

    def test_no_implicit_system_checks(self):
        validate_profile(Profile("x", Command("/does/not/exist")))


if __name__ == "__main__":
    unittest.main()
