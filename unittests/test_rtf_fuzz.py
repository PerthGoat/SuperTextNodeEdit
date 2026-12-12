"""Seeded fuzz coverage for the RTF subset used by the editor and search."""
import json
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
        for value in ['1114112', '-32769', '9' * 30, '9' * 5000]:
            with self.subTest(digits=len(value)), self.assertRaises(RTFParseError):
                RTFParser('{\\u' + value + '?}').parseme()

    def test_signed_and_unsigned_unicode_runs_match_utf16_decoder(self):
        rng = random.Random(3301)
        for case in range(300):
            units = [rng.choice([rng.randrange(0x10000), rng.randrange(0xd800, 0xe000)])
                     for _ in range(rng.randrange(1, 40))]
            encoded = b''.join(unit.to_bytes(2, 'little') for unit in units)
            values = [u - 65536 if u >= 32768 and rng.randrange(2) else u for u in units]
            source = '{' + ''.join(rf'\u{value}?' for value in values) + '}'
            with self.subTest(case=case):
                self.assertEqual(encoded.decode('utf-16-le', 'replace'), rtf_to_plain_text(source))

    def test_box_payload_mutations_preserve_surrounding_search_text(self):
        rng = random.Random(3302)
        for case in range(150):
            text = rng.choice([None, False, 0, ['nested'], {}, '\ud800', 'café', '😀'])
            payload = json.dumps(dict(text=text, width=20, height=4, side='left')).encode()
            source = r'{before{\*\supertextascii ' + payload.hex() + '}after}'
            expected = text if isinstance(text, str) and text != '\ud800' else ''
            with self.subTest(case=case):
                self.assertEqual('before' + expected + 'after', rtf_to_plain_text(source))
