"""Robust extraction of inline JavaScript from the WebUI HTML.

The tests here used to cut JS out of ``templates/index.html`` with chains of
``html.split(marker)``: any marker text that also appeared outside the
``<script>`` blocks -- in an attribute, an HTML comment, or Jinja markup --
would silently shift the slice or blow up with a bare ``IndexError``.  These
helpers parse the document with ``html.parser.HTMLParser`` first (issues
#1034 / #1051), so markers are only ever searched inside real script blocks
and a missing marker raises ``ValueError`` naming it.
"""

from html.parser import HTMLParser


class _ScriptCollector(HTMLParser):
    """Collects the text of every inline ``<script>`` block, in document order.

    ``<script src=...>`` tags carry no inline code and are skipped.  The
    parser switches to CDATA mode inside ``<script>``/``<style>`` elements, so
    JS operators, comments, and Jinja braces reach ``handle_data`` verbatim.
    """

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.blocks = []
        self._open = False
        self._has_src = False
        self._buf = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._open = True
            self._has_src = any(name == "src" for name, _ in attrs)
            self._buf = []

    def handle_startendtag(self, tag, attrs):
        # The default implementation opens and immediately closes the tag,
        # which would record a bogus empty block for a self-closing
        # <script/>; only non-script tags fall through to the normal pair.
        if tag != "script":
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "script" and self._open:
            self._open = False
            if not self._has_src:
                self.blocks.append("".join(self._buf))
            self._buf = []
            self._has_src = False

    def handle_data(self, data):
        if self._open:
            self._buf.append(data)


def inline_scripts(html):
    """The body of every inline ``<script>`` block, in document order."""
    collector = _ScriptCollector()
    collector.feed(html)
    collector.close()
    return collector.blocks


def script_region(html, start_marker, end_marker):
    """The text between ``start_marker`` and ``end_marker``, searched only
    inside inline ``<script>`` blocks.

    Raises ``ValueError`` naming whichever marker is missing -- a loud,
    diagnosable failure instead of the ``IndexError`` or silently shifted
    slice the raw ``html.split`` idiom produced.
    """
    for block in inline_scripts(html):
        if start_marker not in block:
            continue
        after = block.split(start_marker, 1)[1]
        if end_marker not in after:
            raise ValueError("end marker %r not found after start marker %r"
                             % (end_marker, start_marker))
        return after.split(end_marker, 1)[0]
    raise ValueError("start marker %r not found in any inline <script> block"
                     % start_marker)


def function_body(html, signature):
    """The body of the first function whose ``signature`` appears inside an
    inline ``<script>`` block.

    ``signature`` must end with the function's opening ``{`` (e.g.
    ``"        function renderAiSpend(d) {"``).  The closing brace is located
    by counting braces while skipping string literals, template literals,
    comments, and regex literals -- a regex character class may contain a
    quote (``/Let's Encrypt/i``), which would otherwise end a string skip
    early and desynchronise the count.  Returns the text between the
    signature's opening brace and its matching closing brace, excluding both.
    """
    if not signature.endswith("{"):
        raise ValueError("function signature %r must end with an opening brace"
                         % signature)
    for block in inline_scripts(html):
        if signature not in block:
            continue
        return _matched_body(block, block.index(signature) + len(signature))
    raise ValueError("function %r not found in any inline <script> block"
                     % signature)


def _matched_body(block, start):
    """``block[start:close]`` where ``block[close]`` is the ``}`` matching the
    ``{`` at ``block[start - 1]``; strings, comments, and regexes are skipped."""
    depth = 1
    i = start
    size = len(block)
    while i < size:
        char = block[i]
        if char in "'\"`":
            i = _skip_literal(block, i)
            continue
        if char == "/" and i + 1 < size:
            following = block[i + 1]
            if following == "/":
                newline = block.find("\n", i)
                i = size if newline < 0 else newline
                continue
            if following == "*":
                end = block.find("*/", i + 2)
                i = size if end < 0 else end + 2
                continue
            if _regex_allowed(block, i):
                i = _skip_regex(block, i)
                continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if not depth:
                return block[start:i]
        i += 1
    raise ValueError("unterminated function body: no matching closing brace")


def _skip_literal(block, i):
    """Index just past the string/template literal starting at ``block[i]``."""
    quote = block[i]
    size = len(block)
    i += 1
    while i < size:
        char = block[i]
        if char == "\\":
            i += 2
            continue
        if char == quote:
            return i + 1
        if quote == "`" and char == "$" and block[i + 1:i + 2] == "{":
            i = _skip_substitution(block, i + 1)
            continue
        i += 1
    raise ValueError("unterminated string literal")


def _skip_substitution(block, i):
    """Index just past the ``${...}`` template substitution starting at
    ``block[i] == '{'``; nested literals and braces are tracked."""
    depth = 1
    size = len(block)
    i += 1
    while i < size:
        char = block[i]
        if char in "'\"`":
            i = _skip_literal(block, i)
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if not depth:
                return i + 1
        i += 1
    raise ValueError("unterminated template substitution")


def _skip_regex(block, i):
    """Index just past the regex literal (plus flags) starting at
    ``block[i] == '/'``."""
    size = len(block)
    i += 1
    in_class = False
    while i < size:
        char = block[i]
        if char == "\\":
            i += 2
            continue
        if char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif char == "/" and not in_class:
            i += 1
            while i < size and block[i].isalpha():
                i += 1
            return i
        i += 1
    raise ValueError("unterminated regex literal")


_REGEX_PRECEDERS = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "case",
                   "throw", "new", "delete", "void", "yield", "await",
                   "do", "else"}


def _regex_allowed(block, i):
    """Best-effort: does the ``/`` at ``block[i]`` open a regex literal?

    True when the previous significant character is an operator/punctuation
    that can precede one, a keyword such as ``return``, or the block start --
    the classic heuristic.  A previous identifier, number, ``)``, or ``]``
    means division instead.
    """
    j = i - 1
    while j >= 0 and block[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    char = block[j]
    if char in _REGEX_PRECEDERS:
        return True
    if not (char.isalnum() or char == "_"):
        return False
    while j >= 0 and (block[j].isalnum() or block[j] == "_"):
        j -= 1
    return block[j + 1:].lower() in _REGEX_KEYWORDS