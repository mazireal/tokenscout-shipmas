"""trust_env_proxies: aiohttp sessions must honor proxy env when present.

uagents creates aiohttp.ClientSession() without trust_env=True, which breaks
mailbox/manifest calls on hosts whose egress requires a proxy. These tests
fake the aiohttp module so they run offline without the dependency.
"""

import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import agent


class _FakeSession:
    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs


def _fake_aiohttp():
    module = types.ModuleType("aiohttp")
    module.ClientSession = _FakeSession
    return module


class TrustEnvProxiesTests(unittest.TestCase):
    def test_noop_without_proxy_env(self):
        fake = _fake_aiohttp()
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.dict(sys.modules, {"aiohttp": fake}):
                self.assertFalse(agent.trust_env_proxies())
        self.assertIs(fake.ClientSession, _FakeSession)

    def test_patches_session_when_proxy_env_present(self):
        fake = _fake_aiohttp()
        env = {"https_proxy": "http://proxy.invalid:8080"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.dict(sys.modules, {"aiohttp": fake}):
                self.assertTrue(agent.trust_env_proxies())
                # Idempotent: second call keeps the same wrapper.
                wrapper = fake.ClientSession
                self.assertTrue(agent.trust_env_proxies())
                self.assertIs(fake.ClientSession, wrapper)
        session = fake.ClientSession()
        self.assertEqual(session.kwargs.get("trust_env"), True)
        # Explicit caller choice still wins.
        session = fake.ClientSession(trust_env=False)
        self.assertEqual(session.kwargs.get("trust_env"), False)

    def test_sanitizes_bracketed_no_proxy_entries(self):
        fake = _fake_aiohttp()
        env = {
            "https_proxy": "http://proxy.invalid:8080",
            "NO_PROXY": "localhost,127.0.0.1,[::1]",
            "no_proxy": "[::1],localhost",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.dict(sys.modules, {"aiohttp": fake}):
                self.assertTrue(agent.trust_env_proxies())
                self.assertEqual(os.environ["NO_PROXY"], "localhost,127.0.0.1")
                self.assertEqual(os.environ["no_proxy"], "localhost")

    def test_noop_when_aiohttp_missing(self):
        env = {"HTTPS_PROXY": "http://proxy.invalid:8080"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.dict(sys.modules, {"aiohttp": None}):
                self.assertFalse(agent.trust_env_proxies())


if __name__ == "__main__":
    unittest.main()
