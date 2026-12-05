import pytest

from src.domain.evaluation import (
    EvalSample,
    classify_outcome,
    compute_eval_metrics,
)


def test_classify_outcome():
    assert classify_outcome(True, True) == "TP"
    assert classify_outcome(True, False) == "FP"
    assert classify_outcome(False, False) == "TN"
    assert classify_outcome(False, True) == "FN"


def test_compute_eval_metrics_empty():
    metrics = compute_eval_metrics([])
    assert metrics.total == 0
    assert metrics.tp == 0
    assert metrics.fp == 0
    assert metrics.tn == 0
    assert metrics.fn == 0
    assert metrics.precision == 0.0
    assert metrics.recall == 0.0
    assert metrics.f1 == 0.0
    assert metrics.accuracy == 0.0
    assert metrics.score_mae is None
    assert metrics.score_mae_count == 0
    assert metrics.parse_error_count == 0
    assert metrics.parse_error_rate == 0.0
    assert metrics.avg_latency_ms is None


def test_compute_eval_metrics_and_mae_denominator():
    samples = [
        # TP with expected_score (abs err = 1)
        EvalSample(
            predicted_notify=True,
            expected_notify=True,
            predicted_score=8,
            expected_score=9,
            parse_ok=True,
            latency_ms=100,
        ),
        # FP with expected_score (abs err = 6)
        EvalSample(
            predicted_notify=True,
            expected_notify=False,
            predicted_score=8,
            expected_score=2,
            parse_ok=True,
            latency_ms=200,
        ),
        # TN without expected_score
        EvalSample(
            predicted_notify=False,
            expected_notify=False,
            predicted_score=2,
            expected_score=None,
            parse_ok=True,
            latency_ms=150,
        ),
        # FN without expected_score
        EvalSample(
            predicted_notify=False,
            expected_notify=True,
            predicted_score=5,
            expected_score=None,
            parse_ok=True,
            latency_ms=150,
        ),
        # Parse error: counts in total & parse_error_count, not credited as TN
        EvalSample(
            predicted_notify=None,
            expected_notify=False,
            predicted_score=None,
            expected_score=None,
            parse_ok=False,
            latency_ms=400,
        ),
    ]

    metrics = compute_eval_metrics(samples)
    assert metrics.total == 5
    assert metrics.tp == 1
    assert metrics.fp == 1
    assert metrics.tn == 1
    assert metrics.fn == 1
    assert metrics.parse_error_count == 1
    assert metrics.parse_error_rate == pytest.approx(0.2)
    assert metrics.precision == pytest.approx(0.5)
    assert metrics.recall == pytest.approx(0.5)
    assert metrics.f1 == pytest.approx(0.5)
    # Accuracy = (1 + 1) / 5 = 0.4 (parse error lowers accuracy rather than inflating TN)
    assert metrics.accuracy == pytest.approx(0.4)
    # MAE computed strictly on the 2 scored items: (1 + 6) / 2 = 3.5
    assert metrics.score_mae_count == 2
    assert metrics.score_mae == pytest.approx(3.5)
    assert metrics.avg_latency_ms == pytest.approx(200.0)

