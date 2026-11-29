"""Seeded fuzz coverage for the RTF subset used by the editor and search."""
import random
import unittest

from src.RTFParser import RTFParseError, RTFParser
from src.search_index import rtf_to_plain_text


class RTFParserFuzzTests(unittest.TestCase):
    def test_generated_nested_documents_preserve_visible_text(self):
        rng = random.Random(7081849)

        def group(depth):
            parts = []
            visible = []
            for _ in range(rng.randrange(1, 8)):
                if depth and rng.randrange(4) == 0:
                    source, plain = group(depth - 1)
                else:
                    plain = rng.choice('abc 09{}\\\n\t☃é😀')
                    source = {'\n': r'\par ', '\t': r'\tab '}.get(plain, plain)
                    if plain in '{}\\':
                        source = '\\' + plain
                    elif ord(plain) > 127:
                        source = rf'\u{ord(plain)}?'
                parts.append(source)
                visible.append(plain)
            return '{' + ''.join(parts) + '}', ''.join(visible)

        for case in range(300):
            source, expected = group(4)
            with self.subTest(case=case):
                self.assertEqual(expected, rtf_to_plain_text(source))
                with self.assertRaises(RTFParseError):
                    RTFParser(source[:-1]).parseme()

    def test_random_edits_produce_tokens_or_parser_errors(self):
        rng = random.Random(196)
        seed = r'{\rtf1\ansi {\b heading}\par body \u9731?}'
        for case in range(500):
            candidate = seed
            for _ in range(rng.randrange(1, 8)):
                position = rng.randrange(len(candidate) + 1)
                fragment = rng.choice(['', '{', '}', '\\', r'\u²?', r'\u9999999?', '9', '?'])
                candidate = candidate[:position] + fragment + candidate[position + rng.randrange(2):]
            with self.subTest(case=case):
                try:
                    result = RTFParser(candidate).parseme()
                except RTFParseError:
                    continue
                self.assertIsInstance(result, list)

    def test_overlong_unicode_escape_raises_parser_error(self):
        with self.assertRaises(RTFParseError):
            RTFParser('{\\u' + '9' * 5000 + '?}').parseme()
