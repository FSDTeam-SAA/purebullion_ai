"""Render assistant replies into HTML and equivalent display text."""

import re
from dataclasses import dataclass
from html.parser import HTMLParser

from markdown_it import MarkdownIt

_MARKDOWN = (
    MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").disable("image")
)
_ESCAPED_MARKUP = re.compile(r"\\([*#_`])|^([ \t]*)\\([-+])(?=[ \t])", re.MULTILINE)
_INCOMPLETE_WORD = re.compile(r"\S*\Z")
_UNFINISHED_FORMATTING = re.compile(r"[*_`|\[\]\\]|(?m:^[ \t]*[#>-]+\s*$)")
_TRAILING_NUMBER = re.compile(r"\d[.,]?$")


@dataclass(frozen=True)
class RenderedReply:
    text: str
    html: str


class _DisplayText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.in_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.in_table = True

    def handle_data(self, data: str) -> None:
        # Use cell and row boundaries instead of newlines from the HTML source.
        if not self.in_table or data != "\n":
            self.parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "ol", "ul", "blockquote"}:
            self.parts.append("\n")
        elif tag in {"th", "td"}:
            self.parts.append("\t")
        elif tag == "tr":
            self.parts.append("\n")
        elif tag == "table":
            self.in_table = False


def render_reply(content: str) -> RenderedReply:
    # Older replies can contain backslashes before list and emphasis markers.
    markup = _ESCAPED_MARKUP.sub(r"\1\2\3", content)
    html = _MARKDOWN.render(markup).strip()
    display = _DisplayText()
    display.feed(html)
    display.close()
    text = "".join(display.parts).replace("\t\n", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return RenderedReply(text=text, html=html)


def preview_text(content: str) -> str:
    """Keep unfinished words, Markdown, and numeric units out of the live preview."""
    previous_lines, _, current_line = content.rpartition("\n")
    complete = previous_lines if "|" in current_line else _INCOMPLETE_WORD.sub("", content, count=1)
    reply = render_reply(complete)
    if _UNFINISHED_FORMATTING.search(reply.text):
        return ""
    if not reply.html.endswith("</table>") and _TRAILING_NUMBER.search(reply.text):
        return ""
    return reply.text
