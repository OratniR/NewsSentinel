from typing import Any


def should_trigger_notification(analysis: dict[str, Any], min_score: int) -> bool:
    """
    Determines if a notification should be sent based on the analysis and monitor configuration.

    Args:
        analysis: Dictionary containing 'score' (int) and 'notify' (bool).
        min_score: The minimum score required to trigger a notification.

    Returns:
        bool: True if notification should be sent, False otherwise.
    """
    score: int = analysis.get("score", 0)
    explicit_notify: bool = analysis.get("notify", False)

    return explicit_notify or score >= min_score
