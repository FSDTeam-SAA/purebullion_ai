from pb_ai.assistant.reply_format import preview_text, render_reply


def test_chat_markup_is_rendered_as_html_and_readable_text() -> None:
    reply = render_reply("S&P 500\n\n" r"\- \*\*Open\*\*: $734.16" "\n- **High**: $736.15")

    assert reply.text == "S&P 500\n\nOpen: $734.16\nHigh: $736.15"
    assert reply.html == (
        "<p>S&amp;P 500</p>\n<ul>\n<li><strong>Open</strong>: $734.16</li>\n"
        "<li><strong>High</strong>: $736.15</li>\n</ul>"
    )


def test_chat_html_never_passes_raw_tags_or_unsafe_links() -> None:
    reply = render_reply(
        "[Source](https://example.com/a/2026) and [invalid](javascript:example)\n\n"
        "<iframe src=x></iframe> ![remote image](https://example.com/image.png)"
    )

    assert '<a href="https://example.com/a/2026">Source</a>' in reply.html
    assert 'href="javascript:' not in reply.html
    assert "<iframe" not in reply.html
    assert "<img" not in reply.html


def test_comparison_preview_emits_only_complete_table_rows() -> None:
    header = "| ETF | Price |\n| --- | --- |\n"
    assert preview_text("| ETF | Price |") == ""
    assert preview_text(header + "| SPY | $681.") == "ETF\tPrice"
    assert preview_text(header + "| SPY | $681.12 |\n| QQQ | $") == "ETF\tPrice\nSPY\t$681.12"
