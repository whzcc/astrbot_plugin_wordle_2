from __future__ import annotations

import asyncio
import random
import time
from pathlib import Path

from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.star import Context, Star
from astrbot.core.star.filter.command import GreedyStr
from spellchecker import SpellChecker

from .game import Game, WORD, compile_patterns, load_words, pattern_matches, render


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

    async def _play(self, event: AstrMessageEvent, action: str):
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
            if action in ("", "开始") or action.isascii() and action.isdigit() or action.startswith("开始 "):
                arg = action.removeprefix("开始").strip()
                size = int(arg) if arg.isascii() and arg.isdigit() and len(arg) <= 2 else 5 if not arg else 0
                if size not in self.words:
                    return "该长度暂无词库，支持：" + "、".join(map(str, sorted(self.words))), None
                if game:
                    return "当前已有游戏，请先结束后再开始。", None
                if len(self.sessions) >= 256:
                    return "当前游戏过多，请稍后重试。", None
                word = random.choice(list(self.words[size]))
                game = Game(word, self.words[size][word])
                self.sessions[session] = (game, time.monotonic())
                return f"开始 {size} 字母 Wordle！共 {game.attempts} 次机会。直接发送英文单词猜测。", None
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
            # Snapshot under the lock, render outside it.
            snapshot = Game(game.answer, game.definition, list(game.guesses), set(game.hints))
        async with self.render_slots:
            try:
                return text, await asyncio.to_thread(render, snapshot, self.root / "MinecraftAE.ttf")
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

    @filter.llm_tool(name="whzc_wordle_game")
    async def wordle_tool(self, event: AstrMessageEvent, action: str) -> str:
        """在用户明确要求时操作当前会话的 Wordle 游戏。不得代替用户猜词、开始或结束，除非用户明确要求。不泄漏游戏答案。
        
        Args:
            action(string): 开始、开始 6、提示、结束，或用户明确输入的英文猜测单词
        """
        if not self.settings.get("enable_llm_tool", True):
            return "Wordle AI 工具已关闭。"
        if event.get_extra(CLAIM):
            return "本条消息已由 Wordle 处理，请勿重复操作。"
        if not isinstance(action, str) or len(action) > 80:
            return "无效 Wordle 操作。"
        action = action.strip()
        if action not in ("开始", "提示", "结束") and not action.startswith("开始 ") and not WORD.fullmatch(action):
            return "无效 Wordle 操作，请使用开始、开始加词长、提示、结束或猜词。"
        event.set_extra(CLAIM, True)
        try:
            message, picture = await self._play(event, action)
            if picture:
                try:
                    await event.send(MessageChain(chain=[Image.fromBytes(picture)]))
                except Exception as exc:
                    self.logger.warning("Wordle: image send unavailable (%s)", type(exc).__name__)
            return message
        except Exception as exc:
            self.logger.error("Wordle: tool failure (%s)", type(exc).__name__)
            return "Wordle 操作失败，管理员可查看日志。"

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
        if entry and time.monotonic() - entry[1] <= self.ttl and WORD.fullmatch(text) and (len(text) == len(entry[0].answer) or event.is_at_or_wake_command):
            if self.settings.get("require_wake_for_guess", False) and not event.is_at_or_wake_command:
                return
            async for result in self._reply(event, text):
                yield result
