from __future__ import annotations

import asyncio
import json
import random
import re
import time
from pathlib import Path

from astrbot.api.agents import TextPart
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.star.filter.command import GreedyStr
from spellchecker import SpellChecker

from .game import Game, WORD, compile_patterns, load_words, pattern_matches, render, requested_length


TOOL_EVENT = "whzc.wordle.operations"


def wants_restart(text):
    """Conservative confirmation for replacing an active game."""
    if re.search(r"怎么重开|如何重开|如果|假如|能否介绍|(?:别|不要|不想|不用|不需要|不打算|取消|不)\s*(?:再|给我|帮我)?(?:换|重|开|再来)|do not|don't", text, re.I):
        return False
    return bool(re.search(
        r"重开|重新(?:开始|开|来)|再(?:开|来)一局|换(?:词|局)|"
        r"换(?:成|为|到|一?个|一|新)?\s*(?:.{0,10}(?:字母|单词|一局)|[0-9两三四五六七八九十]+(?:个)?$|词|局)|"
        r"算了[，, ]*开|结束.{0,12}(?:再开|再来|开一局)|\b(?:restart|new game|start over)\b",
        text, re.I))


CLAIM = "whzc.wordle.handled"

_active = None


class CommandEnabled(filter.CustomFilter):
    def filter(self, event, cfg):
        return _active is not None and bool(_active.settings.get("enable_command", True))


class ListenerEnabled(filter.CustomFilter):
    def filter(self, event, cfg):
        return _active is not None and _active._should_listen(event)


class Wordle(Star):
    def __init__(self, context: Context, config: dict):
        super().__init__(context, config)
        global _active
        self.settings = config
        _active = self
        self.sessions = {}
        self.words = {}
        self.lock = asyncio.Lock()
        self.render_slots = asyncio.Semaphore(3)
        self.speller = None
        self.patterns = ()
        self.root = Path(__file__).parent
        self.ttl = 4 * 3600
        self.font_path = self.root / "MinecraftAE.ttf"
        if context is not None:
            self.font_path = StarTools.get_data_dir("astrbot_plugin_wordle_2") / "board.ttf"

    async def initialize(self):
        self.words = await asyncio.to_thread(load_words, self.root / "wordlist")
        self.speller = await asyncio.to_thread(SpellChecker)
        try:
            self.patterns = compile_patterns(str(self.settings.get("custom_word_list", "")))
        except Exception:
            self.logger.warning("Wordle: invalid custom regex; custom patterns disabled.")
        self.logger.info("Wordle: loaded %s words", sum(map(len, self.words.values())))

    def _prune(self):
        now = time.monotonic()
        for key, (_, touched) in list(self.sessions.items()):
            if now - touched > self.ttl:
                self.sessions.pop(key, None)

    async def _play(self, event: AstrMessageEvent, action: str, llm_hosted=False):
        session = event.unified_msg_origin
        action = action.strip()
        async with self.lock:
            self._prune()
            entry = self.sessions.get(session)
            game = entry[0] if entry else None
            if action in ("结束", "停止"):
                if not game:
                    return "游戏尚未开始。", None
                self.sessions.pop(session, None)
                return f"游戏结束，答案：{game.answer} · {game.definition}", None
            if action in ("提示", "hint"):
                if not game:
                    return "游戏尚未开始。", None
                self.sessions[session] = (game, time.monotonic())
                return "提示：" + game.hint(), None
            if action in ("提示含义", "提示类别") and llm_hosted:
                if not game:
                    return "游戏尚未开始。", None
                if not self.settings.get("llm_knows_answer", True):
                    return "语义及类别提示已关闭，可请求字母提示。", None
                if not game.definition.strip() or game.definition == "暂无释义":
                    return "词库释义不足，无法提供可靠提示。", None
                self.sessions[session] = (game, time.monotonic())
                kind = "含义线索" if action == "提示含义" else "所属类别"
                return f"仅根据本局释义给出{kind}，无法确定就说明线索不足。不透露拼写，不增加字母。", None
            restart = action == "重开" or action.startswith("重开 ")
            if restart or action in ("", "开始") or action.isascii() and action.isdigit() or action.startswith("开始 "):
                arg = action.removeprefix("重开" if restart else "开始").strip()
                size = len(game.answer) if restart and game else 5
                if arg:
                    size = int(arg) if arg.isascii() and arg.isdigit() and len(arg) <= 2 else 0
                if not self.words.get(size):
                    return "该长度暂无词库，支持：" + "、".join(map(str, sorted(self.words))), None
                if game and not restart:
                    return "当前已有游戏，请先结束后再开始。", None
                if not game and len(self.sessions) >= 256:
                    return "当前游戏过多，请稍后重试。", None
                previous = ""
                if restart and game and re.search(r"(?:告诉|公布|揭晓|显示|看看|说出).{0,8}答案", event.get_message_str()):
                    previous = f"上局答案：{game.answer} · {game.definition}。"
                choices = list(self.words[size])
                if game and len(choices) > 1 and game.answer in self.words[size]:
                    choices.remove(game.answer)
                word = random.choice(choices)
                game = Game(word, self.words[size][word], llm_hosted=llm_hosted)
                self.sessions[session] = (game, time.monotonic())
                return previous + f"开始 {size} 字母 Wordle！共 {game.attempts} 次机会。直接发送英文单词猜测。", None
            if not game:
                return "游戏尚未开始，请输入 /猜单词。", None
            word = action.upper()
            if not WORD.fullmatch(word) or len(word) != len(game.answer):
                return f"请输入 {len(game.answer)} 个英文字母。", None
            if word in game.guesses:
                return "这个单词已经猜过了！", None
            allowed = (word in self.words.get(len(word), {}) or
                       pattern_matches(self.patterns, word) or
                       (self.speller is not None and word.lower() in self.speller))
            if not allowed:
                return "未在词库中找到这个单词，请检查拼写。", None
            game.guess(word)
            text = f"剩余 {game.attempts - len(game.guesses)} 次机会。"
            if game.won:
                text = f"恭喜猜中！{game.answer} · {game.definition}"
            elif game.done:
                text = f"机会用尽，答案：{game.answer} · {game.definition}"
            if game.done:
                self.sessions.pop(session, None)
            else:
                self.sessions[session] = (game, time.monotonic())
            if llm_hosted and event.get_extra(TOOL_EVENT):
                event.get_extra(TOOL_EVENT)["snapshot"] = self._host_state(event)
            # Snapshot under the lock, render outside it.
            snapshot = Game(game.answer, game.definition, list(game.guesses), set(game.hints))
        async with self.render_slots:
            try:
                return text, await asyncio.to_thread(render, snapshot, self.font_path)
            except Exception as exc:
                self.logger.warning("Wordle board render failed (%s)", type(exc).__name__)
                return text + "\n棋盘暂时无法生成。", None

    def _claim(self, event):
        if event.get_extra(CLAIM):
            return False
        event.set_extra(CLAIM, True)
        event.stop_event()
        return True

    async def _reply(self, event, action):
        if not self._claim(event):
            return
        try:
            message, picture = await self._play(event, action)
            yield event.chain_result([Plain(message), Image.fromBytes(picture)]) if picture else event.plain_result(message)
        except Exception as exc:
            self.logger.error("Wordle: game failure (%s)", type(exc).__name__)
            yield event.plain_result("Wordle 暂时无法处理，管理员可查看日志。")

    @filter.custom_filter(CommandEnabled)
    @filter.command("猜单词")
    async def wordle(self, event: AstrMessageEvent, action: GreedyStr):
        if not self.settings.get("enable_command", True):
            return
        async for result in self._reply(event, action):
            yield result

    def _host_state(self, event):
        self._prune()
        entry = self.sessions.get(event.unified_msg_origin)
        if not entry:
            return {"active": False, "supported_lengths": sorted(self.words)}
        return {"active": True, "supported_lengths": sorted(self.words),
                **entry[0].host_state(self.settings.get("llm_knows_answer", True))}

    HOST_RULES = ("你是 Wordle 主持人，工具状态是唯一事实依据。开始、猜词、提示、结束必须调用工具，"
                  "不得替用户猜词或擅自操作。明确换局时只调用一次 restart，无需先 end。沿用当前人格和用户语言。引擎负责判定和次数。marks: 0=灰/不存在，1=黄/位置错误，2=绿/位置正确。"
                  "仅用自己的自然语气简短转述结果，不复读棋盘、不要重复发送图片。"
                  "host_only_answer 和 host_only_definition 仅供主持人：游戏中不得直接公布答案，"
                  "语义及类别提示必须与真实释义相符，释义不足时说明无法判断；未提供真实释义时只提供工具的字母提示，不得编造。"
                  "用户明确索要答案时先结束游戏再公布。不得宣称不支持实际支持的词长。")

    @filter.on_llm_request()
    async def host_context(self, event, req):
        if not self.settings.get("enable_llm_tool", True):
            return
        async with self.lock:
            self._prune()
            entry = self.sessions.get(event.unified_msg_origin)
            if not entry or not entry[0].llm_hosted:
                return
            state = self._host_state(event)
        # Per-turn state belongs at the end of the user message, not in the
        # cacheable system prompt. Do not restore this snapshot into later turns.
        req.extra_user_content_parts.append(TextPart(
            text="<wordle_host_context>\n" + self.HOST_RULES
            + "\n当前真实游戏状态：" + json.dumps(state, ensure_ascii=False)
            + "\n</wordle_host_context>"
        ).mark_as_temp())

    @filter.llm_tool(name="whzc_wordle_game")
    async def wordle_tool(self, event: AstrMessageEvent, action: str, length: int = 0, guess: str = "", hint_type: str = "letter") -> str:
        """主持真实 Wordle 游戏。用户明确开始游戏时必须调用 start；有指定词长时必须传 length（支持多种长度，不局限 5）。
        用户明确要求换局时仅调用 restart，不先结束。用户输入猜测单词时调用 guess；询问线索调用 hint；询问状态调用 status；明确结束或索要答案调用 end。
        不得自行猜词、模拟游戏或编造提示；根据工具真实状态自然简洁回复，游戏进行中不得泄露主持人答案。

        Args:
            action(string): start、restart、guess、hint、status、end 之一
            length(number): start 或 restart 的词长，用户指定就必须填写，如 3、4、6；0 表示未指定，重开沿用当前长度，无游戏默认 5
            guess(string): guess 时填写用户实际输入的英文单词；其他操作留空
            hint_type(string): hint 时按请求选择 letter 字母、meaning 含义、category 类别。含义和类别不揭示字母
        """
        if not self.settings.get("enable_llm_tool", True):
            return "Wordle AI 工具已关闭。"
        if not isinstance(action, str) or len(action) > 80:
            return "无效 Wordle 操作。"
        action = action.strip()
        aliases = {"重开":"restart", "开始":"start", "提示":"hint", "结束":"end", "停止":"end", "状态":"status"}
        if action.startswith("开始 "):
            suffix = action[3:].strip()
            if not suffix.isascii() or not suffix.isdigit() or len(suffix)>2:
                return "无效词长。"
            length, action = int(suffix), "start"
        else:
            action = aliases.get(action, action)
        if action not in ("start","restart","guess","hint","status","end") and WORD.fullmatch(action):
            guess, action = action, "guess"
        if action not in ("start","restart","guess","hint","status","end"):
            return "无效 Wordle 操作。"
        if action == "status":
            async with self.lock:
                return self.HOST_RULES + "\n" + json.dumps(self._host_state(event), ensure_ascii=False)
        if event.get_extra(CLAIM) and not event.get_extra(TOOL_EVENT):
            return "本条消息已由指令处理，请停止操作。"
        raw = event.get_message_str().strip()
        switch = wants_restart(raw)
        if action == "restart" and not switch:
            return "未确认换局，保留原游戏。请先询问玩家，本轮停止调用。"
        # Older models sometimes issue end then start. Never remove the old
        # session before a valid replacement exists.
        if action == "end" and switch:
            if event.get_extra(TOOL_EVENT):
                return "本条消息已有游戏操作，请停止调用并依据最新状态回复。"
            return "旧局仍保留，请直接调用 restart 并传入目标长度。"
        if action == "start" and switch:
            action = "restart"
        if action in ("start", "restart"):
            explicit = requested_length(raw)
            if explicit is not None:
                length = explicit
            if (isinstance(length, bool) or not isinstance(length, (int, float))
                    or not 0 <= length <= 64 or int(length) != length or explicit == 0):
                return "无效词长，支持：" + "、".join(map(str, sorted(self.words)))
            operation = "重开" if action == "restart" else "开始"
            if action == "start" and not length:
                length = 5
            if length:
                operation += " " + str(int(length))
        elif action == "guess":
            if not isinstance(guess, str) or not WORD.fullmatch(guess.strip()):
                return "无效猜测，请提供用户实际输入的英文单词。"
            operation = guess.strip().upper()
            if not re.search(r"(?<![a-z])" + re.escape(operation) + r"(?![a-z])", raw, re.I):
                return "猜测必须与用户实际输入的单词一致。"
        elif action == "hint":
            if not isinstance(hint_type, str) or hint_type not in ("letter", "meaning", "category"):
                return "提示类型无效，请选择 letter、meaning 或 category。"
            operation = {"letter":"提示", "meaning":"提示含义", "category":"提示类别"}[hint_type]
        else:
            operation = "结束"

        record = event.get_extra(TOOL_EVENT)
        if record is None:
            record = {"lock": asyncio.Lock(), "results": {}}
            event.set_extra(TOOL_EVENT, record)
            event.set_extra(CLAIM, True)
        async with record["lock"]:
            results = record["results"]
            if operation in results:
                return results[operation]
            if results:
                return "本条消息的游戏操作已完成，请依据已有结果回答，停止继续操作。"
            try:
                message, picture = await self._play(event, operation, llm_hosted=True)
                state = record.get("snapshot") or self._host_state(event)
                result = self.HOST_RULES + "\n本次操作结果：" + message + "\n真实状态：" + json.dumps(state, ensure_ascii=False)
            except Exception as exc:
                self.logger.error("Wordle: tool failure (%s)", type(exc).__name__)
                result, picture = "Wordle 操作失败，管理员可查看日志。", None
            results[operation] = result
            if picture:
                try:
                    await event.send(MessageChain(chain=[Image.fromBytes(picture)]))
                except Exception as exc:
                    self.logger.warning("Wordle: image send unavailable (%s)", type(exc).__name__)
            return result

    async def terminate(self):
        global _active
        if _active is self:
            _active = None
        self.sessions.clear()

    def _should_listen(self, event):
        text = event.get_message_str().strip()
        if not text or text.startswith("/") or event.get_extra(CLAIM):
            return False
        if self.settings.get("enable_event_listener", False):
            if text in ("猜单词提示", "猜单词结束"):
                return True
            if (not event.is_at_or_wake_command or not self.settings.get("enable_command", True)) and (text == "猜单词" or text.startswith("猜单词 ")):
                return True
        entry = self.sessions.get(event.unified_msg_origin)
        if entry and entry[0].llm_hosted and self.settings.get("enable_llm_tool", True) and event.is_at_or_wake_command:
            return False
        return bool(entry and time.monotonic() - entry[1] <= self.ttl
                    and WORD.fullmatch(text) and (len(text) == len(entry[0].answer) or event.is_at_or_wake_command)
                    and (not self.settings.get("require_wake_for_guess", False) or event.is_at_or_wake_command))

    @filter.custom_filter(ListenerEnabled)
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def message(self, event: AstrMessageEvent):
        text = event.get_message_str().strip()
        if not text or text.startswith("/") or event.get_extra(CLAIM):
            return
        if self.settings.get("enable_event_listener", False):
            # Avoid handling the same normalized wake command twice.
            if text == "猜单词提示":
                action = "提示"
            elif text == "猜单词结束":
                action = "结束"
            elif (not event.is_at_or_wake_command or not self.settings.get("enable_command", True)) and (text == "猜单词" or text.startswith("猜单词 ")):
                action = text.removeprefix("猜单词").strip()
            else:
                action = None
            if action is not None:
                async for result in self._reply(event, action):
                    yield result
                return
        entry = self.sessions.get(event.unified_msg_origin)
        if entry and entry[0].llm_hosted and self.settings.get("enable_llm_tool", True) and event.is_at_or_wake_command:
            return
        if entry and time.monotonic() - entry[1] <= self.ttl and WORD.fullmatch(text) and (len(text) == len(entry[0].answer) or event.is_at_or_wake_command):
            if self.settings.get("require_wake_for_guess", False) and not event.is_at_or_wake_command:
                return
            async for result in self._reply(event, text):
                yield result
