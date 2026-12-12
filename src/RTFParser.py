import json
import re


class RTFParseError(ValueError):
    pass


def first_command(group):
    return next((t[1] for t in group if isinstance(t, tuple) and t[0] == 'RTFCMD'), None)


def flatten_tokens(group):
    for token in group:
        if isinstance(token, list):
            yield from flatten_tokens(token)
        else:
            yield token


def find_group(group, command, *, direct=False):
    """Find a descendant by destination, optionally allowing preceding controls."""
    for child in group:
        if not isinstance(child, list):
            continue
        matches = ('RTFCMD', command) in child if direct else first_command(child) == command
        if matches:
            return child
        found = find_group(child, command, direct=direct)
        if found is not None:
            return found
    return None


def group_value(group, command):
    if ('RTFCMD', command) not in group:
        group = find_group(group, command) or find_group(group, command, direct=True)
    return ''.join(value for kind, value in flatten_tokens(group or ())
                   if kind in {'TEXT', 'CMDPARAM'} and value.strip())


def decode_ascii_box(encoded):
    """Validate box metadata before passing its text to Tk or the search index."""
    try:
        value = json.loads(bytes.fromhex(encoded).decode('utf-8'))
        if not isinstance(value, dict) or not isinstance(value.get('text'), str):
            raise ValueError('Invalid ASCII box text')
        value['text'].encode('utf-8')
        int(value['width'])
        int(value['height'])
        if value['side'] not in ('left', 'right'):
            raise ValueError('Invalid ASCII box position')
        return value
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise RTFParseError('Invalid ASCII box') from exc


class RTFParser:
    WHITESPACE = " \t\f\r\n\x00"
    TEXT_SPAN = re.compile(r'[^{}\\ \t\f\r\n\x00]+')
    UNICODE = re.compile(r'\\u(-?[0-9]+)\?')

    def __init__(self, rtfdata):
        self.rtf_text = rtfdata

    def parseme(self):
        # RTF documents are one root group. Any non-whitespace after that group
        # is treated as malformed input instead of silently ignored.
        tokens, pos = self._parse_group(0, 1)

        while pos < len(self.rtf_text) and self.rtf_text[pos] in self.WHITESPACE:
            pos += 1

        if pos != len(self.rtf_text):
            raise self._error(pos, "unexpected content after root group")

        return tokens

    def _parse_group(self, pos, level):
        if level > 200:
            raise self._error(pos, "group nesting is too deep")
        if pos >= len(self.rtf_text) or self.rtf_text[pos] != "{":
            raise self._error(pos, "expected opening brace")

        pos += 1
        tokens = []

        # A group is a balanced brace block containing nested groups, escaped
        # commands/characters, and plain text spans.
        while pos < len(self.rtf_text):
            char = self.rtf_text[pos]

            if char == "{":
                nested_tokens, pos = self._parse_group(pos, level + 1)
                tokens.append(nested_tokens)
            elif char == "}":
                return tokens, pos + 1
            elif char == "\\":
                token, pos = self._parse_escape(pos, level)
                tokens.append(token)
            else:
                token, pos = self._parse_text(pos, level)
                tokens.append(token)

        raise self._error(pos, "missing closing brace")

    def _parse_escape(self, pos, level):
        escaped_pos = pos + 1

        if escaped_pos >= len(self.rtf_text):
            raise self._error(pos, "dangling escape")

        escaped = self.rtf_text[escaped_pos]

        # These are literal text escapes in RTF, not commands.
        if escaped in "\\{}":
            return self._text_token(escaped, level), escaped_pos + 1

        # Unicode escapes are the only command-like form this parser evaluates.
        # Everything else remains an RTFCMD token for the UI layer to interpret.
        if escaped == 'u' and (match := self.UNICODE.match(self.rtf_text, pos)):
            codepoint = self._unicode_value(match)
            end = match.end()
            # Accept signed UTF-16 pairs from other writers as well as the
            # editor's older full-codepoint escapes. Tk cannot use lone halves.
            if 0xD800 <= codepoint <= 0xDBFF:
                low = self.UNICODE.match(self.rtf_text, end)
                if low and 0xDC00 <= (unit := self._unicode_value(low)) <= 0xDFFF:
                    codepoint = 0x10000 + ((codepoint - 0xD800) << 10) + (unit - 0xDC00)
                    end = low.end()
            if 0xD800 <= codepoint <= 0xDFFF:
                codepoint = 0xFFFD
            return self._text_token(chr(codepoint), level), end

        return self._parse_command(pos)

    def _unicode_value(self, match):
        try:
            value = int(match[1])
        except ValueError:
            raise self._error(match.start(), 'invalid unicode escape') from None
        if not -0x8000 <= value <= 0x10FFFF:
            raise self._error(match.start(), 'invalid unicode escape')
        return value + 0x10000 if value < 0 else value

    def _parse_command(self, pos):
        match = self.TEXT_SPAN.match(self.rtf_text, pos + 1)
        if not match:
            raise self._error(pos, "expected command after escape")

        # Consume exactly one whitespace delimiter.
        end = match.end()
        if end < len(self.rtf_text) and self.rtf_text[end] in self.WHITESPACE:
            end += 1
        return ("RTFCMD", match[0]), end

    def _parse_text(self, pos, level):
        if self.rtf_text[pos] in self.WHITESPACE:
            return self._text_token(self.rtf_text[pos], level), pos + 1

        # Hex attachment/image payloads can be hundreds of megabytes. Scan in
        # C rather than visiting every byte in the Python interpreter.
        match = self.TEXT_SPAN.match(self.rtf_text, pos)
        text_end = match.end() if match else pos

        if text_end == pos:
            raise self._error(pos, "expected text")

        return self._text_token(self.rtf_text[pos:text_end], level), text_end

    def _text_token(self, text, level):
        # Root group text is document content. Text inside nested groups is kept
        # as command parameter data, preserving the previous parser contract.
        return ("TEXT" if level == 1 else "CMDPARAM", text)

    @staticmethod
    def _error(pos, message) -> RTFParseError:
        return RTFParseError(f"{message} at position {pos}")
