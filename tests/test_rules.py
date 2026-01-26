from src.domain.rules import should_trigger_notification


def test_should_trigger_notification_logic():
    # Case 1: Score below threshold, notify False -> False
    assert (
        should_trigger_notification({"score": 5, "notify": False}, min_score=7) is False
    )

    # Case 2: Score meets threshold, notify False -> True
    assert (
        should_trigger_notification({"score": 7, "notify": False}, min_score=7) is True
    )

    # Case 3: Score exceeds threshold, notify False -> True
    assert (
        should_trigger_notification({"score": 9, "notify": False}, min_score=7) is True
    )

    # Case 4: Score below threshold, but notify True (Force notify) -> True
    assert (
        should_trigger_notification({"score": 2, "notify": True}, min_score=7) is True
    )

    # Case 5: Missing keys (defaults) -> False
    assert should_trigger_notification({}, min_score=7) is False
