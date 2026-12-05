import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_PROMPT_NAME = "v1-default"

DEFAULT_SYSTEM_PROMPT = (
    "You are a specialized market intelligence analyst.\n"
    "Your job is to evaluate news articles against a specific user hypothesis "
    "and return a strict JSON object."
)

DEFAULT_USER_PROMPT_TEMPLATE = """User Hypothesis: "{{hypothesis}}"

Input Article:
Title: "{{title}}"
Snippet: "{{summary}}"
Source: "{{source}}"

Analyze the article.
1. Assign a Relevance Score (0-10).
   - 10: Critical update directly impacting the hypothesis.
   - 0: Irrelevant.
2. Provide a 1-sentence reasoning.

Return JSON:
{
  "score": int,
  "reasoning": str,
  "notify": bool  // True if score >= {{min_score}}
}"""

ALLOWED_PLACEHOLDERS: frozenset[str] = frozenset(
    {"hypothesis", "title", "summary", "source", "min_score"}
)
REQUIRED_PLACEHOLDERS: frozenset[str] = frozenset({"hypothesis", "title", "min_score"})
RECOMMENDED_PLACEHOLDERS: frozenset[str] = frozenset({"summary", "source"})

_KNOWN_PLACEHOLDER_RE = re.compile(
    r"\{\{(hypothesis|title|summary|source|min_score)\}\}"
)


@dataclass(frozen=True)
class PromptConfig:
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    user_prompt_template: str = DEFAULT_USER_PROMPT_TEMPLATE
    temperature: float = 0.2
    top_p: float = 0.95
    model_name: str | None = None
    prompt_version_id: int | None = None
    prompt_version_name: str = DEFAULT_PROMPT_NAME


@dataclass(frozen=True)
class RenderedPrompt:
    system_prompt: str
    user_prompt: str
    prompt_hash: str

    def to_messages(self) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if self.system_prompt.strip():
            messages.append({"role": "system", "content": self.system_prompt})
        messages.append({"role": "user", "content": self.user_prompt})
        return messages


@dataclass(frozen=True)
class TemplateValidationResult:
    errors: list[str]
    warnings: list[str]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def _scan_double_braces(template: str, label: str) -> tuple[set[str], list[str]]:
    """Scan a template for {{...}} tokens and unbalanced double braces."""
    found: set[str] = set()
    errors: list[str] = []
    idx = 0
    length = len(template)

    while idx < length:
        open_pos = template.find("{{", idx)
        close_pos = template.find("}}", idx)

        if close_pos != -1 and (open_pos == -1 or close_pos < open_pos):
            errors.append(
                f"{label}: unexpected closing '}}}}' without matching '{{{{' at offset {close_pos}"
            )
            idx = close_pos + 2
            continue

        if open_pos == -1:
            break

        next_open = template.find("{{", open_pos + 2)
        next_close = template.find("}}", open_pos + 2)

        if next_close == -1:
            errors.append(
                f"{label}: unclosed '{{{{' without matching '}}}}' at offset {open_pos}"
            )
            break

        if next_open != -1 and next_open < next_close:
            errors.append(
                f"{label}: nested or unclosed '{{{{' before '}}}}' at offset {open_pos}"
            )
            idx = next_open
            continue

        token = template[open_pos + 2 : next_close].strip()
        if not token:
            errors.append(f"{label}: empty placeholder '{{{{}}}}' at offset {open_pos}")
        elif token not in ALLOWED_PLACEHOLDERS:
            errors.append(
                f"{label}: unknown placeholder '{{{{{token}}}}}' "
                f"(allowed: {', '.join(sorted(ALLOWED_PLACEHOLDERS))})"
            )
        else:
            found.add(token)

        idx = next_close + 2

    return found, errors


def validate_prompt_template(
    user_template: str, system_template: str = ""
) -> TemplateValidationResult:
    """Validate double-brace balance, allowed names, and required placeholders."""
    errors: list[str] = []
    warnings: list[str] = []

    if not user_template.strip():
        errors.append("user_prompt_template must not be empty")
        return TemplateValidationResult(errors=errors, warnings=warnings)

    sys_tokens, sys_errors = _scan_double_braces(system_template, "system_prompt")
    user_tokens, user_errors = _scan_double_braces(
        user_template, "user_prompt_template"
    )
    errors.extend(sys_errors)
    errors.extend(user_errors)

    all_tokens = sys_tokens | user_tokens

    missing_required = sorted(REQUIRED_PLACEHOLDERS - all_tokens)
    for token in missing_required:
        errors.append(f"missing required placeholder '{{{{{token}}}}}'")

    missing_recommended = sorted(RECOMMENDED_PLACEHOLDERS - all_tokens)
    for token in missing_recommended:
        warnings.append(f"recommended placeholder '{{{{{token}}}}}' is not used")

    return TemplateValidationResult(errors=errors, warnings=warnings)


def compute_prompt_hash(system_prompt: str, user_prompt: str) -> str:
    payload = f"SYSTEM:\n{system_prompt}\n---\nUSER:\n{user_prompt}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def render_prompt(
    system_template: str,
    user_template: str,
    *,
    hypothesis: str,
    article: Mapping[str, str | None],
    min_score: int,
) -> RenderedPrompt:
    """Render system and user prompts via single-pass replacement of known tokens.

    Article text containing literal braces or {{title}} is never double-substituted.
    None values coerce to empty strings; unknown {{...}} tokens stay verbatim.
    """
    values: dict[str, str] = {
        "hypothesis": hypothesis or "",
        "title": article.get("title") or "",
        "summary": article.get("summary") or "",
        "source": article.get("source") or "",
        "min_score": str(min_score),
    }

    def _replace(match: re.Match[str]) -> str:
        return values[match.group(1)]

    rendered_system = _KNOWN_PLACEHOLDER_RE.sub(_replace, system_template or "")
    rendered_user = _KNOWN_PLACEHOLDER_RE.sub(_replace, user_template or "")
    return RenderedPrompt(
        system_prompt=rendered_system,
        user_prompt=rendered_user,
        prompt_hash=compute_prompt_hash(rendered_system, rendered_user),
    )

