"""Session-independent Wordle rules, word lists and image rendering."""
from __future__ import annotations

import json
import random
import re
import regex
from collections import Counter
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MIN_WORD_LENGTH = 2
MAX_WORD_LENGTH = 64
WORD = re.compile(rf"[a-zA-Z]{{{MIN_WORD_LENGTH},{MAX_WORD_LENGTH}}}\Z")


def requested_length(text: str) -> int | None:
    """Recognize explicit numeric or common Chinese word lengths in user text."""
    numbers = r"[0-9]{1,3}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九]"
    matches = re.findall(rf"(?<![0-9])({numbers})\s*(?:个|位)?\s*(?:字母|[- ]?letters?\b)|(?:词长|长度)\s*(?:为|是|[：:=])?\s*({numbers})(?![0-9])", text, re.I)
    values = set()
    chinese = dict(zip("一二两三四五六七八九十", (1,2,2,3,4,5,6,7,8,9,10)))
    for a, b in matches:
        value = a or b
        if "十" in value:
            tens, ones = value.split("十")
            values.add(chinese.get(tens, 1) * 10 + chinese.get(ones, 0))
        else:
            values.add(int(value) if value.isascii() and value.isdigit() else chinese[value])
    return values.pop() if len(values) == 1 else None


def feedback(answer: str, guess: str) -> tuple[int, ...]:
    if len(answer) != len(guess):
        raise ValueError("length mismatch")
    result = [0] * len(answer)
    remaining = Counter()
    for i, (a, b) in enumerate(zip(answer, guess)):
        if a == b:
            result[i] = 2
        else:
            remaining[a] += 1
    for i, letter in enumerate(guess):
        if result[i] != 2 and remaining[letter]:
            result[i] = 1
            remaining[letter] -= 1
    return tuple(result)


def load_words(directory: Path) -> dict[int, dict[str, str]]:
    by_length: dict[int, dict[str, str]] = {}
    for path in sorted(directory.glob("*.json")):
        with path.open(encoding="utf-8-sig") as stream:
            data = json.load(stream)
        if not isinstance(data, dict):
            raise ValueError(f"Invalid dictionary: {path.name}")
        for key, value in data.items():
            if WORD.fullmatch(key):
                definition = value.get("中释", "") if isinstance(value, dict) else value
                by_length.setdefault(len(key), {})[key.upper()] = str(definition or "暂无释义")
    if not by_length:
        raise ValueError("No usable words")
    return by_length


def compile_patterns(text: str):
    patterns = []
    for value in text.split(";"):
        value = value.strip()
        if value:
            patterns.append(regex.compile(value, regex.I))
    return tuple(patterns)


def pattern_matches(patterns, word):
    for pattern in patterns:
        try:
            if pattern.fullmatch(word, timeout=0.02):
                return True
        except TimeoutError:
            continue
    return False


@dataclass
class Game:
    answer: str
    definition: str
    guesses: list[str] = field(default_factory=list)
    hints: set[int] = field(default_factory=set)
    llm_hosted: bool = False

    @property
    def attempts(self): return len(self.answer) + 1

    @property
    def won(self): return bool(self.guesses and self.guesses[-1] == self.answer)

    @property
    def done(self): return self.won or len(self.guesses) >= self.attempts

    def guess(self, word: str):
        word = word.upper()
        if self.done or len(word) != len(self.answer) or not WORD.fullmatch(word):
            raise ValueError("invalid guess")
        if word in self.guesses:
            raise ValueError("duplicate")
        self.guesses.append(word)
        return feedback(self.answer, word)

    def hint(self):
        known = self.hints | {i for word in self.guesses for i, pair in enumerate(zip(self.answer, word)) if pair[0] == pair[1]}
        unknown = [i for i in range(len(self.answer)) if i not in known]
        if len(known) < len(self.answer) - 1 and unknown:
            self.hints.add(random.choice(unknown))
            known |= self.hints
        return " ".join(c if i in known else "_" for i, c in enumerate(self.answer))

    def host_state(self, reveal: bool = False) -> dict:
        known = self.hints | {i for word in self.guesses for i, pair in enumerate(zip(self.answer, word)) if pair[0] == pair[1]}
        state = {"length": len(self.answer), "remaining": self.attempts - len(self.guesses),
                 "guesses": [{"word": word, "marks": feedback(self.answer, word)} for word in self.guesses],
                 "known_letters": " ".join(c if i in known else "_" for i, c in enumerate(self.answer))}
        if reveal:
            state.update(host_only_answer=self.answer, host_only_definition=self.definition)
        return state


def render(game: Game, font_path: Path) -> bytes:
    n, rows, margin = len(game.answer), game.attempts, 22
    cell = max(24, min(56, 1440 // max(n, rows)))
    image = Image.new("RGB", (n * cell + margin * 2, rows * cell + margin * 2), "#f5f5f0")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype(str(font_path), int(cell * 0.60))
    except OSError:
        font = ImageFont.load_default(size=int(cell * 0.58))
    for row in range(rows):
        guess = game.guesses[row] if row < len(game.guesses) else ""
        marks = feedback(game.answer, guess) if guess else []
        for i in range(n):
            x, y = margin + i * cell, margin + row * cell
            color = ["#787c7e", "#c9b458", "#538d4e"][marks[i]] if guess else "#ffffff"
            draw.rounded_rectangle((x+2,y+2,x+cell-3,y+cell-3), radius=5, fill=color, outline="#c6c8c9", width=1)
            if guess:
                draw.text((x+cell/2, y+cell/2), guess[i], anchor="mm", font=font, fill="white")
    buf = BytesIO()
    image.save(buf, "JPEG", quality=95)
    return buf.getvalue()
