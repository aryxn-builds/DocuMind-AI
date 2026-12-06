import pytest

from app.services.answer_format import format_answer, markdown_complete


def test_flattened_table_and_html_break_are_repaired():
    text = "| Item | Result | | --- | --- | | Alpha | 2 |\n<br>Done [Source: 7]"
    answer, sources = format_answer(text, {"7"})
    assert answer.startswith("| Item | Result |\n| --- | --- |\n| Alpha | 2 |")
    assert "Done [Source: 1]" in answer
    assert sources == ["7"]


def test_model_escaped_table_preserves_code_and_math():
    raw = "\n".join([r"\| Name \| Count \|", r"\| --- \| --- \|", r"\| A \| 2 \|"])
    code = "\n\n~~~text\n" + r"\| can be literal [Source: 88]" + "\n~~~"
    math = r"$x_{a\|b}$"
    answer, sources = format_answer(raw + code + "\n\n" + math + " [Source: 5]", {"5"})
    assert code in answer
    assert math in answer
    assert "| Name | Count |\n| --- | --- |" in answer
    assert sources == ["5"]


@pytest.mark.parametrize("answer", [
    "No citation.",
    "Unknown [Source: 9].",
    "External \u30105\u2020L1-L2\u3011 [Source: 2]",
    "`[Source: 2]`",
])
def test_answers_without_exclusively_verified_citations_fail_closed(answer):
    assert format_answer(answer, {"2"}) == ("", [])


def test_rewrites_sources_in_display_order():
    assert format_answer("One [Source: 4], two [Source: 2], one [Source: 4]", {"2", "4"}) == (
        "One [Source: 1], two [Source: 2], one [Source: 1]",
        ["4", "2"],
    )


def test_repair_only_explicit_known_source_numbers():
    assert format_answer("Total is 42 [Source 7].", {"7"}) == ("Total is 42 [Source: 1].", ["7"])
    assert format_answer("Total is 42 [Source 8].", {"7"}) == ("", [])
    assert format_answer("Total is 42.", {"7"}) == ("", [])


def test_incomplete_markdown_and_raw_html_are_rejected():
    assert not markdown_complete("Example [Source: 1]\n~~~\nincomplete")
    assert not markdown_complete("<div>Example</div> [Source: 1]")
    assert markdown_complete("Use `<div>` [Source: 1].\n~~~\n<div>\n~~~")
