"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from shared import accounts, users
from shared.accounts import AccountStore, AdminLocked, AdminUnavailable, NameTaken, WrongCode


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "users"
        self.store = AccountStore(self.root)

    def test_bad_names_are_refused(self):
        for name in ("", "   ", "​", "a\x00b", "x" * 41):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.login(name, existing_ok=False)
        user, _ = self.store.login("  Alex   Chen ", existing_ok=False)
        self.assertEqual(user.name, "Alex Chen")

    def test_same_name_in_another_case_or_unicode_form_is_one_account(self):
        alex, _ = self.store.login("Alex Chen", existing_ok=False)
        with self.assertRaises(NameTaken) as ctx:
            self.store.login("ALEX chen", existing_ok=False)
        self.assertEqual(ctx.exception.name, "Alex Chen")
        again, _ = self.store.login("alex chen", existing_ok=True)
        self.assertEqual(again, alex)
        zoe, _ = self.store.login("Zoë", existing_ok=False)
        self.assertEqual(self.store.login("Zoë", existing_ok=True)[0].id, zoe.id)

    def test_tokens_resolve_until_logout_and_only_their_hash_is_stored(self):
        user, first = self.store.login("Alex", existing_ok=False)
        _, second = self.store.login("Alex", existing_ok=True)
        self.assertEqual(self.store.resolve(first).user, user)
        self.assertNotIn(first.encode(), (self.root / "accounts.sqlite").read_bytes())
        self.store.logout(first)
        self.assertIsNone(self.store.resolve(first))
        self.assertIsNotNone(self.store.resolve(second))
        for bad in (None, "", "nope"):
            self.assertIsNone(self.store.resolve(bad))

    def test_a_login_lasts_90_days_after_its_last_use(self):
        _, token = self.store.login("Alex", existing_ok=False)
        real, day = accounts.time.time(), 86400
        with mock.patch.object(accounts.time, "time", side_effect=lambda: self.now):
            self.now = real + 89 * day
            self.assertIsNotNone(self.store.resolve(token))
            self.now = real + 170 * day  # renewed by the use on day 89
            self.assertIsNotNone(self.store.resolve(token))
            self.now = real + 261 * day
            self.assertIsNone(self.store.resolve(token))

    def test_rename_keeps_the_account_and_refuses_a_used_name(self):
        user, token = self.store.login("Alex", existing_ok=False)
        self.store.login("Priya", existing_ok=False)
        with self.assertRaises(NameTaken):
            self.store.rename(user.id, "priya")
        self.assertEqual(self.store.rename(user.id, "ALEX").name, "ALEX")
        self.store.rename(user.id, "Sasha")
        resolved = self.store.resolve(token).user
        self.assertEqual((resolved.id, resolved.name, resolved.root), (user.id, "Sasha", user.root))

    def test_admin_code(self):
        _, token = self.store.login("Alex", existing_ok=False)
        login = self.store.resolve(token)
        with mock.patch.dict(os.environ, {"AURIGASQL_ADMIN_CODE": ""}), self.assertRaises(AdminUnavailable):
            self.store.try_admin(login.token_hash, "")
        with mock.patch.dict(os.environ, {"AURIGASQL_ADMIN_CODE": "sesame"}):
            for _ in range(5):
                with self.assertRaises(WrongCode):
                    self.store.try_admin(login.token_hash, "guess")
            _, fresh = self.store.login("Alex", existing_ok=True)
            fresh_hash = self.store.resolve(fresh).token_hash
            with self.assertRaises(AdminLocked):  # signing in again doesn't reset the count
                self.store.try_admin(fresh_hash, "sesame")
            later = accounts.time.monotonic() + 61
            with mock.patch.object(accounts.time, "monotonic", return_value=later):
                self.store.try_admin(fresh_hash, "sesame")
            self.assertTrue(self.store.resolve(fresh).admin)
            self.assertFalse(self.store.resolve(token).admin)  # the right belongs to one login
        for code in ("", "changed"):  # a new code ends the rights the old one gave
            with mock.patch.dict(os.environ, {"AURIGASQL_ADMIN_CODE": code}):
                self.assertFalse(self.store.resolve(fresh).admin)
                self.assertFalse(self.store.resolve(token).admin)


class ModeTests(unittest.TestCase):
    def test_single_user_mode_has_no_user_and_multi_user_mode_demands_one(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": ""}):
            self.assertIsNone(users.current_user())
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": "true", "AURIGASQL_DESKTOP": ""}):
            with self.assertRaises(users.MissingUserError):
                users.current_user()
            alex = users.User("a", "Alex", Path("/tmp/a"))
            with users.bind_user(alex):
                self.assertEqual(users.current_user(), alex)
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": "true", "AURIGASQL_DESKTOP": "1"}):
            self.assertTrue(users.multi_user_enabled())  # the desktop app has a sign-in too


if __name__ == "__main__":
    unittest.main()
