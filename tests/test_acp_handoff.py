"""Exercise the patched ACP methods up to their real runtime launch boundary."""

from __future__ import annotations

import ast
import asyncio
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
VIBE = ROOT / ".cache/patched/vibe/vibe/acp"
spec = spec_from_file_location("bridge_metadata", VIBE / "host_system_prompt.py")
metadata = module_from_spec(spec)
spec.loader.exec_module(metadata)


class InvalidRequestError(Exception):
    pass


class ReachedRuntime(Exception):
    pass


def patched_methods() -> type:
    """Compile the actual patched methods, stubbing unrelated startup services.

    No model, network, credential, keyring, or upstream package is needed. The
    test stops precisely where ACP hands SessionOptions to LocalHarnessHost.
    """
    tree = ast.parse((VIBE / "agent.py").read_text(encoding="utf-8"))
    agent = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "VibeAcpAgent")
    selected = []
    for node in agent.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name in {"new_session", "load_session", "_create_session"}:
            node.decorator_list = []
            selected.append(node)
    agent.bases = []
    agent.decorator_list = []
    agent.body = selected
    minimal = ast.Module(
        body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), agent],
        type_ignores=[],
    )
    ast.fix_missing_locations(minimal)
    namespace = {
        "Path": Path,
        "parse_host_system_prompt": metadata.parse_host_system_prompt,
        "InvalidRequestError": InvalidRequestError,
        "NewSessionIntent": lambda: "new",
        "ResumeSessionIntent": lambda session: session,
        "AcpClientToolHandler": lambda client: client,
        "LocalHarnessOptions": SimpleNamespace,
        "SessionOptions": SimpleNamespace,
        "_project_acp_mcp_servers": lambda servers: servers,
        "AppServerResponseError": type("AppServerResponseError", (Exception,), {}),
    }
    exec(compile(minimal, str(VIBE / "agent.py"), "exec"), namespace)
    return namespace["VibeAcpAgent"]


class RecordingAgent(patched_methods()):
    def __init__(self):
        self.client = object()
        self.opened = []

    def _supports_user_input(self):
        return True

    def _client_descriptor(self):
        return "offline-client"

    async def _start_session(self, options):
        self.opened.append(options)
        await asyncio.sleep(0)
        raise ReachedRuntime


def envelope(text):
    return {metadata.BRIDGE_META_KEY: {"version": 1, "systemPrompt": text}}


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_session_maps_the_exact_text_to_runtime_system_prompt(self):
        agent = RecordingAgent()
        text = "  Host role\nUnicode instruction \u7231\u4e3d\u4e1d\n"
        with self.assertRaises(ReachedRuntime):
            await agent.new_session("/test/workspace", **envelope(text))
        config = agent.opened[0].session_options
        self.assertEqual(config.system_prompt, text)
        self.assertEqual(config.cwd, str(Path("/test/workspace")))
        self.assertEqual(config.mcp_servers, [])

    async def test_missing_metadata_preserves_default_prompt_selection(self):
        agent = RecordingAgent()
        with self.assertRaises(ReachedRuntime):
            await agent.new_session("/test/workspace", unrelated_metadata=True)
        self.assertIsNone(agent.opened[0].session_options.system_prompt)

    async def test_load_passes_the_supplied_prompt_to_resumed_runtime(self):
        agent = RecordingAgent()
        with self.assertRaises(ReachedRuntime):
            await agent.load_session("/test/workspace", "saved-session", **envelope("Host role"))
        self.assertEqual(agent.opened[0].session, "saved-session")
        self.assertEqual(agent.opened[0].session_options.system_prompt, "Host role")

    async def test_invalid_metadata_rejects_before_opening_a_session(self):
        malformed = [None, [], {}, {"version": True, "systemPrompt": "role"}, {"version": 2, "systemPrompt": "role"}]
        malformed += [{"version": 1, "systemPrompt": value} for value in [None, "", " \n", [], {"role": "system"}]]
        for value in malformed:
            with self.subTest(value=value):
                agent = RecordingAgent()
                with self.assertRaises(InvalidRequestError):
                    await agent.new_session("/test/workspace", **{metadata.BRIDGE_META_KEY: value})
                self.assertEqual(agent.opened, [])

    async def test_parallel_clients_keep_independent_runtime_prompts(self):
        agent = RecordingAgent()
        results = await asyncio.gather(
            agent.new_session("/client-a", **envelope("Client A role")),
            agent.new_session("/client-b", **envelope("Client B role")),
            return_exceptions=True,
        )
        self.assertTrue(all(isinstance(value, ReachedRuntime) for value in results))
        actual = {record.session_options.cwd: record.session_options.system_prompt for record in agent.opened}
        self.assertEqual(actual, {str(Path("/client-a")): "Client A role", str(Path("/client-b")): "Client B role"})


if __name__ == "__main__":
    unittest.main()
