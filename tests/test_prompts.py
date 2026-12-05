from src.domain.prompts import (
    DEFAULT_SYSTEM_PROMPT,
    DEFAULT_USER_PROMPT_TEMPLATE,
    render_prompt,
    validate_prompt_template,
)


def test_default_prompt_template_is_valid():
    result = validate_prompt_template(
        DEFAULT_USER_PROMPT_TEMPLATE, DEFAULT_SYSTEM_PROMPT
    )
    assert result.is_valid is True
    assert result.errors == []
    assert result.warnings == []


def test_render_prompt_article_contains_braces():
    rendered = render_prompt(
        DEFAULT_SYSTEM_PROMPT,
        DEFAULT_USER_PROMPT_TEMPLATE,
        hypothesis="Track {{title}} and {json} updates",
        article={
            "title": "News about {{hypothesis}} & {chip}",
            "summary": None,
            "source": "Tech {{min_score}} Daily",
        },
        min_score=8,
    )

    assert "Track {{title}} and {json} updates" in rendered.user_prompt
    assert "News about {{hypothesis}} & {chip}" in rendered.user_prompt
    assert 'Snippet: ""' in rendered.user_prompt
    assert "Tech {{min_score}} Daily" in rendered.user_prompt
    assert "True if score >= 8" in rendered.user_prompt
    assert '{\n  "score": int,' in rendered.user_prompt

    # Deterministic hash
    rendered_again = render_prompt(
        DEFAULT_SYSTEM_PROMPT,
        DEFAULT_USER_PROMPT_TEMPLATE,
        hypothesis="Track {{title}} and {json} updates",
        article={
            "title": "News about {{hypothesis}} & {chip}",
            "summary": None,
            "source": "Tech {{min_score}} Daily",
        },
        min_score=8,
    )
    assert rendered.prompt_hash == rendered_again.prompt_hash

    # Unknown placeholder left verbatim if passed directly
    unknown_rendered = render_prompt(
        "",
        "Hello {{title}} {{unknown_var}} {{min_score}}",
        hypothesis="H",
        article={"title": "T"},
        min_score=6,
    )
    assert unknown_rendered.user_prompt == "Hello T {{unknown_var}} 6"


def test_validate_prompt_template_required_and_unknown():
    missing_min_score = validate_prompt_template(
        "Hypothesis: {{hypothesis}}\nTitle: {{title}}"
    )
    assert missing_min_score.is_valid is False
    assert any("min_score" in err for err in missing_min_score.errors)
    assert any("summary" in warn for warn in missing_min_score.warnings)
    assert any("source" in warn for warn in missing_min_score.warnings)

    unknown = validate_prompt_template(
        "{{hypothesis}} {{title}} {{min_score}} {{bad_token}}"
    )
    assert unknown.is_valid is False
    assert any("bad_token" in err for err in unknown.errors)


def test_validate_prompt_template_unbalanced_braces():
    unclosed = validate_prompt_template(
        "H: {{hypothesis} T: {{title}} M: {{min_score}}"
    )
    assert unclosed.is_valid is False
    assert any("{{" in err for err in unclosed.errors)

    stray_close = validate_prompt_template(
        "H: {{hypothesis}} T: {{title}} M: {{min_score}} stray}}"
    )
    assert stray_close.is_valid is False
    assert any("}}" in err for err in stray_close.errors)

    empty_token = validate_prompt_template(
        "{{}} {{hypothesis}} {{title}} {{min_score}}"
    )
    assert empty_token.is_valid is False
    assert any("empty placeholder" in err for err in empty_token.errors)

