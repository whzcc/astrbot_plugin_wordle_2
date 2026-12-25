import importlib
import sys
import types
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from astrbot.core.star.star_handler import star_handlers_registry
from astrbot.core.star.filter.command import CommandFilter, GreedyStr

name = "maintenance_plugin"
pkg = types.ModuleType(name)
pkg.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[name] = pkg
m = importlib.import_module(name + ".main")

class Event:
    def __init__(self, text, wake=False, session="test:GroupMessage:1"):
        self.text = text
        self.is_at_or_wake_command = wake
        self.unified_msg_origin = session
        self.extra = {}
        self.stopped = False
        self.send = AsyncMock()
    def get_message_str(self): return self.text
    def get_extra(self, key): return self.extra.get(key)
    def set_extra(self, key, value): self.extra[key] = value
    def stop_event(self): self.stopped = True
    def plain_result(self, text): return text
    def chain_result(self, chain): return chain

async def collect(gen):
    return [x async for x in gen]

class FrameworkTest(IsolatedAsyncioTestCase):
    async def test_game_and_triggers(self):
        plugin = m.Wordle(None, {})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words = {5: {"APPLE":"苹果"}}
        event = Event("猜单词", True)
        self.assertFalse(m.ListenerEnabled().filter(Event("猜单词"), {}))
        self.assertFalse(m.ListenerEnabled().filter(Event("apple"), {}))
        self.assertIn("开始", (await collect(plugin.wordle(event, "")))[0])
        guess = Event("apple")
        self.assertTrue(m.ListenerEnabled().filter(guess, {}))
        self.assertFalse(m.ListenerEnabled().filter(Event("apple", session="other"), {}))
        self.assertFalse(m.ListenerEnabled().filter(Event("你好"), {}))
        result = await collect(plugin.message(guess))
        self.assertTrue(result and guess.stopped)
        self.assertFalse(m.ListenerEnabled().filter(Event("apple"), {}))
        plugin.settings["enable_event_listener"] = True
        self.assertTrue(m.ListenerEnabled().filter(Event("猜单词"), {}))
        plugin.settings["enable_llm_tool"] = False
        self.assertIn("关闭", await plugin.wordle_tool(Event("猜单词"), "开始"))
        plugin.settings["enable_command"] = False
        self.assertFalse(m.CommandEnabled().filter(Event("猜单词", True), {}))

    async def test_tool_success_and_dedup(self):
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={5:{"APPLE":"苹果"}}
        event=Event("开始")
        self.assertIn("开始",await plugin.wordle_tool(event,"开始"))
        self.assertIn("重复",await plugin.wordle_tool(event,"开始"))
        event=Event("猜苹果")
        self.assertIn("恭喜猜中",await plugin.wordle_tool(event,"APPLE"))
        self.assertEqual(event.send.await_count,1)
        self.assertFalse(plugin.sessions)
        self.assertIn("无效",await plugin.wordle_tool(Event("无效"),"不知道"))
