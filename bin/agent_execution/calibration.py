"""Split positive/negative golden calibration; never hide weak negative recall."""
import math


def evaluate_golden_calibration(cases: list[dict], *, positive_threshold: float = 0.85,
                                negative_recall_threshold: float = 0.90) -> dict:
    for threshold in (positive_threshold, negative_recall_threshold):
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("Calibration thresholds must be between zero and one")
    # Positive means a valid card; a negative prediction means it was intercepted.
    tp = fn = tn = fp = 0
    for case in cases:
        if not isinstance(case, dict) or case.get("expected_label") not in ("positive", "negative"):
            raise ValueError("Each case requires expected_label positive or negative")
        predicted = case.get("predicted_label")
        if predicted is None and isinstance(case.get("passed"), bool):
            predicted = "positive" if case["passed"] else "negative"
        if predicted not in ("positive", "negative"):
            raise ValueError("Each case requires predicted_label or a boolean passed")
        if case["expected_label"] == "positive":
            tp += predicted == "positive"
            fn += predicted == "negative"
        else:
            tn += predicted == "negative"
            fp += predicted == "positive"
    positive_rate = tp / (tp + fn) if tp + fn else None
    negative_recall = tn / (tn + fp) if tn + fp else None
    return {"ok": positive_rate is not None and negative_recall is not None and
            positive_rate >= positive_threshold and negative_recall >= negative_recall_threshold,
            "confusion_matrix": {"true_positive": tp, "false_negative": fn, "true_negative": tn, "false_positive": fp},
            "positive": {"total": tp + fn, "passed": tp, "rejected": fn},
            "negative": {"total": tn + fp, "intercepted": tn, "missed": fp},
            "positive_pass_rate": positive_rate, "negative_recall": negative_recall,
            "positive_threshold": positive_threshold, "negative_recall_threshold": negative_recall_threshold}
