import importlib
import sys
import types
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock
from astrbot.api.agents import TextPart
from astrbot.core.agent.message import dump_messages, load_messages
from astrbot.core.provider.entities import ProviderRequest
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
        first = await plugin.wordle_tool(event,"开始")
        self.assertIn("开始",first)
        self.assertEqual(first,await plugin.wordle_tool(event,"开始"))
        event=Event("我猜 APPLE")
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
        req=ProviderRequest(prompt="提示", system_prompt="original", extra_user_content_parts=[TextPart(text="existing")])
        await plugin.host_context(Event("提示",True),req)
        self.assertEqual(req.system_prompt,"original")
        self.assertEqual(req.extra_user_content_parts[0].text,"existing")
        context=req.extra_user_content_parts[1]
        self.assertIsInstance(context,TextPart)
        self.assertIn("SALVE",context.text)
        self.assertIn("药膏",context.text)
        self.assertTrue(context._no_save)
        assembled=await req.assemble_context()
        self.assertEqual(assembled["content"][0]["text"],"提示")
        self.assertEqual(assembled["content"][1]["text"],"existing")
        self.assertTrue(assembled["content"][2]["_no_save"])
        self.assertIn("SALVE",assembled["content"][2]["text"])
        restored=dump_messages(load_messages([assembled]))
        self.assertNotIn("SALVE",str(restored))
        self.assertIn("existing",str(restored))
        plugin.settings["llm_knows_answer"]=False
        res=await plugin.wordle_tool(Event("提示"),"hint")
        self.assertNotIn("SALVE",res)
        self.assertNotIn("药膏",res)
        req=ProviderRequest(system_prompt="")
        await plugin.host_context(Event("提示"),req)
        self.assertEqual(req.system_prompt,"")
        self.assertNotIn("SALVE",req.extra_user_content_parts[0].text)
        self.assertNotIn("药膏",req.extra_user_content_parts[0].text)
        self.assertIn("SALVE",await plugin.wordle_tool(Event("告诉我答案"),"end"))

    async def test_host_context_isolation_and_cache_prefix(self):
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={5:{"SALVE":"药膏","WATER":"水"}}
        from unittest.mock import patch
        with patch.object(m.random,"choice",return_value="SALVE"):
            await plugin.wordle_tool(Event("开始"),"start")
        before=ProviderRequest(system_prompt="persona")
        await plugin.host_context(Event("提示"),before)
        await plugin.wordle_tool(Event("WATER"),"guess",guess="WATER")
        after=ProviderRequest(system_prompt="persona")
        await plugin.host_context(Event("提示"),after)
        self.assertEqual(before.system_prompt,after.system_prompt)
        self.assertNotEqual(before.extra_user_content_parts[0].text,after.extra_user_content_parts[0].text)
        self.assertIn('"remaining": 5',after.extra_user_content_parts[0].text)
        req=ProviderRequest(system_prompt="persona")
        await plugin.host_context(Event("提示",session="other"),req)
        self.assertEqual(req.extra_user_content_parts,[])
        plugin.settings["enable_llm_tool"]=False
        req=ProviderRequest(system_prompt="persona")
        await plugin.host_context(Event("提示"),req)
        self.assertEqual(req.extra_user_content_parts,[])
        plugin.settings["enable_llm_tool"]=True
        await collect(plugin.wordle(Event("猜单词",session="command"),""))
        req=ProviderRequest(system_prompt="persona")
        await plugin.host_context(Event("提示",session="command"),req)
        self.assertEqual(req.extra_user_content_parts,[])

    async def test_atomic_switch_and_legacy_sequence(self):
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={5:{"APPLE":"苹果"},3:{"CAT":"猫","DOG":"狗"}}
        await plugin.wordle_tool(Event("开始"),"start")
        event=Event("算了，开一局3单词的")
        self.assertIn("保留",await plugin.wordle_tool(event,"end"))
        first=await plugin.wordle_tool(event,"start",3)
        self.assertIn("开始 3 字母",first)
        self.assertNotIn("APPLE",first)
        self.assertEqual(first,await plugin.wordle_tool(event,"restart",3))
        game=plugin.sessions[event.unified_msg_origin][0]
        self.assertIn("暂无词库",await plugin.wordle_tool(Event("换成4字母"),"restart",4))
        self.assertIn("未确认",await plugin.wordle_tool(Event("不要重开"),"restart"))
        self.assertIs(game,plugin.sessions[event.unified_msg_origin][0])
        await collect(plugin.wordle(Event("猜单词 重开",True),"重开"))
        self.assertNotEqual(game.answer,plugin.sessions[event.unified_msg_origin][0].answer)
        self.assertIn("开始 5 字母",(await collect(plugin.wordle(Event("重开 5"),"重开 5")))[0])

    async def test_hint_kinds_and_duplicate_guesses(self):
        import asyncio
        plugin=m.Wordle(None,{})
        self.addAsyncCleanup(plugin.terminate)
        plugin.words={5:{"SALVE":"药膏","WATER":"水"}}
        event=Event("重新开一局")
        await plugin.wordle_tool(event,"restart")
        game=plugin.sessions[event.unified_msg_origin][0]
        for kind, label in (("meaning","含义线索"),("category","所属类别")):
            self.assertIn(label,await plugin.wordle_tool(Event("提示"),"hint",hint_type=kind))
        self.assertFalse(game.hints)
        plugin.settings["llm_knows_answer"]=False
        result=await plugin.wordle_tool(Event("提示"),"hint",hint_type="meaning")
        self.assertIn("已关闭",result)
        self.assertNotIn(game.answer,result)
        event=Event("提示")
        results=await asyncio.gather(*(plugin.wordle_tool(event,"hint") for _ in range(3)))
        self.assertEqual(len(set(results)),1)
        self.assertEqual(len(game.hints),1)
        self.assertFalse(game.guesses)
        event=Event("我猜 WATER 和 SALVE")
        word=next(w for w in plugin.words[5] if w!=game.answer)
        a,b=await asyncio.gather(*(plugin.wordle_tool(event,"guess",guess=word) for _ in range(2)))
        self.assertEqual(a,b)
        self.assertEqual(event.send.await_count,1)
        self.assertIn("停止",await plugin.wordle_tool(event,"guess",guess=game.answer))
        self.assertIn('"remaining": 5',await plugin.wordle_tool(event,"status"))
        self.assertEqual(game.guesses,[word])

    async def test_restart_intent_and_lengths(self):
        for text in ("换个提示","不要换局","如果重开会怎样","告诉我类别","换一个线索"):
            self.assertFalse(m.wants_restart(text),text)
        for text in ("换成三个字母的","这局太难了，换一个简单点的四字母单词","不玩这个了，换个词","算了，重新开一局"):
            self.assertTrue(m.wants_restart(text),text)
        self.assertEqual(m.requested_length("换成十三个字母"),13)
        self.assertEqual(m.requested_length("改为四十五字母"),45)
