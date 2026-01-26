from src.domain.models import Monitor


def test_monitor_creation():
    monitor = Monitor(
        name="Test Monitor", rss_query="test query", hypothesis="test hypothesis"
    )

    assert monitor.name == "Test Monitor"
    assert monitor.rss_query == "test query"
    assert monitor.hypothesis == "test hypothesis"

    # Test default values
    assert monitor.min_score == 7
    assert monitor.is_active is True
    assert monitor.last_run_at is None
    assert monitor.last_run_status is None


def test_monitor_custom_defaults():
    monitor = Monitor(
        name="Custom Monitor",
        rss_query="custom",
        hypothesis="custom",
        min_score=5,
        is_active=False,
    )

    assert monitor.min_score == 5
    assert monitor.is_active is False
