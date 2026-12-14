import json
import os
import unittest
from unittest.mock import patch
from pathlib import Path
from subprocess import CompletedProcess

from ant_swarm import ModelError
from ant_swarm.codex_model import CodexModel, parse_turn
from ant_swarm.colony import TRACE_TOOLS


class CodexModelTests(unittest.TestCase):
    def test_one_call_with_no_host_tools_and_no_api_keys(self):
        def invoke(cmd, *, env, input, cwd, **kwargs):
            for arg in ("--ephemeral", "--ignore-user-config", "read-only", "gpt-6.1-sol"):
                self.assertIn(arg, cmd)
            for key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY"):
                self.assertNotIn(key, env)
            self.assertIn("inspect", input.decode())
            schema = json.loads((Path(cwd) / "decision.json").read_text())
            variants = schema["properties"]["actions"]["items"]["anyOf"]
            self.assertEqual(len(variants), len(TRACE_TOOLS))
            actions = [{"name": "terminal", "arguments": {"command": "inspect"}},
                       {"name": "get_evidence", "arguments": {"ids": [7]}}]
            events = [
                {"type": "item.completed", "item": {"type": "agent_message",
                                                     "text": json.dumps(dict(actions=actions))}},
                {"type": "turn.completed", "usage": {"input_tokens": 90, "cached_input_tokens": 40,
                                                       "output_tokens": 10, "reasoning_output_tokens": 5}},
            ]
            return CompletedProcess(cmd, 0, "\n".join(map(json.dumps, events)).encode(), b"")

        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "dummy", "OPENAI_API_KEY": "dummy"}), \
                patch("ant_swarm.codex_model.subprocess.run", side_effect=invoke):
            reply = CodexModel(executable="codex").generate([dict(role="user", content="inspect")], tools=TRACE_TOOLS)
        self.assertEqual(reply.usage["total_tokens"], 100)
        self.assertEqual(reply.usage["prompt_cache_hit_tokens"], 40)
        self.assertEqual(len(reply.tool_calls), 2)
        self.assertEqual(json.loads(reply.tool_calls[1]["function"]["arguments"]), {"ids": [7]})

    def test_rejects_an_unexpected_local_action(self):
        with self.assertRaisesRegex(ModelError, "unexpected_tool"):
            parse_turn([dict(type="item.started", item=dict(type="command_execution"))], "fake", 1)
