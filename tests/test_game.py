import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from PIL import Image
from game import Game, feedback, render, load_words, compile_patterns, pattern_matches

class GameTest(unittest.TestCase):
    def test_repeated_letter(self):
        self.assertEqual(feedback("APPLE","PAPAL"),(1,1,2,0,1))
        self.assertEqual(feedback("APPLE","PPPPP"),(0,2,2,0,0))
    def test_game(self):
        g=Game("APPLE","苹果")
        self.assertFalse(g.done)
        self.assertEqual(g.guess("apple"),(2,)*5)
        self.assertTrue(g.won)
        self.assertTrue(g.done)
        with self.assertRaises(ValueError): g.guess("APPLE")
    def test_duplicate(self):
        g=Game("APPLE","苹果")
        g.guess("PEACH")
        with self.assertRaisesRegex(ValueError,"duplicate"): g.guess("PEACH")
        self.assertEqual(len(g.guesses),1)
    def test_hint_and_isolation(self):
        a,b=Game("APPLE","苹果"),Game("PEACH","桃")
        self.assertEqual(len(a.hint().replace(" ","").replace("_","")),1)
        self.assertFalse(b.hints)
    def test_wordlist(self):
        with TemporaryDirectory() as temp:
            p=Path(temp)
            (p/"a.json").write_text(json.dumps({"apple":{"中释":"苹果"},"BAD WORD":{}}))
            self.assertEqual(load_words(p),{5:{"APPLE":"苹果"}})
    def test_regex(self):
        self.assertEqual(compile_patterns(" ;"),())
        self.assertTrue(compile_patterns("a....")[0].fullmatch("APPLE"))
    def test_render(self):
        g=Game("APPLE","苹果")
        g.guess("PEACH")
        self.assertEqual(Image.open(BytesIO(render(g,Path("nonexistent.ttf")))).format,"JPEG")

    def test_original_long_words(self):
        words=load_words(Path("wordlist"))
        self.assertIn(45,words)
        word=next(iter(words[45]))
        g=Game(word,words[45][word])
        g.guess(word)
        with Image.open(BytesIO(render(g,Path("nonexistent.ttf")))) as im:
            self.assertLessEqual(max(im.size),4096)
            im.verify()
    def test_regex_timeout(self):
        self.assertFalse(pattern_matches(compile_patterns("(a|aa)+b"),"a"*64))
