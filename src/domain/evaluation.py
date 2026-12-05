from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

OutcomeType = Literal["TP", "FP", "TN", "FN"]


@dataclass(frozen=True)
class EvalSample:
    predicted_notify: bool | None
    expected_notify: bool
    predicted_score: int | None = None
    expected_score: int | None = None
    parse_ok: bool = True
    latency_ms: int | None = None


@dataclass(frozen=True)
class EvalMetrics:
    total: int
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float
    recall: float
    f1: float
    accuracy: float
    score_mae: float | None
    score_mae_count: int
    parse_error_count: int
    parse_error_rate: float
    avg_latency_ms: float | None


def classify_outcome(predicted_notify: bool, expected_notify: bool) -> OutcomeType:
    if predicted_notify and expected_notify:
        return "TP"
    if predicted_notify and not expected_notify:
        return "FP"
    if not predicted_notify and not expected_notify:
        return "TN"
    return "FN"


def compute_eval_metrics(samples: Sequence[EvalSample]) -> EvalMetrics:
    """Compute binary classification metrics, score MAE, parse error rate, and latency.

    Samples with parse_ok=False or predicted_notify=None count toward total and
    parse_error_count (lowering accuracy) without being credited as TP/TN.
    """
    total = len(samples)
    tp = fp = tn = fn = 0
    parse_error_count = 0
    abs_score_errors: list[int] = []
    latencies: list[int] = []

    for sample in samples:
        if sample.latency_ms is not None:
            latencies.append(sample.latency_ms)

        if not sample.parse_ok or sample.predicted_notify is None:
            parse_error_count += 1
            continue

        outcome = classify_outcome(sample.predicted_notify, sample.expected_notify)
        if outcome == "TP":
            tp += 1
        elif outcome == "FP":
            fp += 1
        elif outcome == "TN":
            tn += 1
        else:
            fn += 1

        if sample.predicted_score is not None and sample.expected_score is not None:
            abs_score_errors.append(abs(sample.predicted_score - sample.expected_score))

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (
        (2 * precision * recall / (precision + recall))
        if (precision + recall) > 0
        else 0.0
    )
    accuracy = (tp + tn) / total if total > 0 else 0.0
    score_mae = (
        sum(abs_score_errors) / len(abs_score_errors) if abs_score_errors else None
    )
    parse_error_rate = parse_error_count / total if total > 0 else 0.0
    avg_latency_ms = sum(latencies) / len(latencies) if latencies else None

    return EvalMetrics(
        total=total,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        precision=precision,
        recall=recall,
        f1=f1,
        accuracy=accuracy,
        score_mae=score_mae,
        score_mae_count=len(abs_score_errors),
        parse_error_count=parse_error_count,
        parse_error_rate=parse_error_rate,
        avg_latency_ms=avg_latency_ms,
    )

