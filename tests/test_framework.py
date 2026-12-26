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

    async def test_user_length_fallback_and_structured_actions(self):
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={3:{"CAT":"猫"},4:{"BIRD":"鸟"},5:{"SALVE":"药膏"}}
        for text, size in (("我想玩一个3字母的猜单词游戏",3),("来个四个字母的 Wordle",4)):
            event=Event(text,True)
            result=await plugin.wordle_tool(event,"start")
            self.assertIn(f"开始 {size} 字母",result)
            self.assertIn('"host_only_answer"',result)
            self.assertFalse(plugin._should_listen(Event("cat", True)))
            await plugin.wordle_tool(Event("结束"),"end")
        result=await plugin.wordle_tool(Event("开始 3 字母游戏"),"start",5)
        self.assertIn("开始 3 字母",result)

    async def test_host_state_salve_and_privacy_switch(self):
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={5:{"SALVE":"药膏","WATER":"水"}}
        from unittest.mock import patch
        with patch.object(m.random,"choice",return_value="SALVE"):
            result=await plugin.wordle_tool(Event("开始"),"start",5)
        self.assertIn('"host_only_answer": "SALVE"',result)
        self.assertIn('"host_only_definition": "药膏"',result)
        status=await plugin.wordle_tool(Event("状态"),"status")
        self.assertIn("SALVE",status)
        self.assertNotIn("SALVE",await plugin.wordle_tool(Event("WATER"),"guess",guess="APPLE"))
        res=await plugin.wordle_tool(Event("WATER",True),"guess",guess="WATER")
        self.assertIn('"marks": [0, 2, 0, 1, 0]',res)
        self.assertEqual(len(plugin.sessions["test:GroupMessage:1"][0].guesses),1)
        req=types.SimpleNamespace(system_prompt="original")
        await plugin.host_context(Event("提示",True),req)
        self.assertIn("SALVE",req.system_prompt)
        self.assertIn("original",req.system_prompt)
        plugin.settings["llm_knows_answer"]=False
        res=await plugin.wordle_tool(Event("提示"),"hint")
        self.assertNotIn("SALVE",res)
        self.assertNotIn("药膏",res)
        req=types.SimpleNamespace(system_prompt="")
        await plugin.host_context(Event("提示"),req)
        self.assertNotIn("SALVE",req.system_prompt)
        self.assertIn("SALVE",await plugin.wordle_tool(Event("告诉我答案"),"end"))
