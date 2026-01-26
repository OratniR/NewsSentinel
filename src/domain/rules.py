def should_trigger_notification(analysis: dict, min_score: int) -> bool:
    """
    Determines if a notification should be sent based on the analysis and monitor configuration.

    Args:
        analysis: Dictionary containing 'score' (int) and 'notify' (bool).
        min_score: The minimum score required to trigger a notification.

    Returns:
        bool: True if notification should be sent, False otherwise.
    """
    score = analysis.get("score", 0)
    explicit_notify = analysis.get("notify", False)

    return explicit_notify or score >= min_score
