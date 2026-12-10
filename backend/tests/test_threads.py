"""One person's stuck work must not hold up anyone else.

Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import asyncio
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from shared import threads
from shared.threads import in_thread
from shared.users import User, bind_user, bound_user


class ThreadsTests(unittest.IsolatedAsyncioTestCase):
    def person(self, name):
        return User(f"threads-{name}", name, Path("/tmp") / name)

    async def test_stuck_calls_only_hold_up_the_person_who_made_them(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": "true", "AURIGASQL_DESKTOP": ""}):
            with bind_user(self.person("stuck")):
                stuck = [asyncio.create_task(in_thread(release.wait, 30)) for _ in range(200)]
                await asyncio.sleep(0.05)
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(in_thread(int), 0.2)
            self.assertEqual(await asyncio.wait_for(asyncio.to_thread(int), 5), 0)  # the login check
            with bind_user(self.person("other")):
                self.assertEqual(await asyncio.wait_for(in_thread(int, "7", base=10), 5), 7)
                self.assertEqual((await in_thread(bound_user)).name, "other")
        release.set()
        await asyncio.gather(*stuck)

    async def test_single_user_mode_uses_the_usual_threads(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": ""}), mock.patch.object(threads, "_pool") as pool:
            self.assertEqual(await in_thread(int, "7"), 7)
        pool.assert_not_called()


if __name__ == "__main__":
    unittest.main()
