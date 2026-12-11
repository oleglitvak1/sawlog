"""Plain statistics for timings (design doc step 2, section 4.2)."""
import statistics

NOISY_CV = 0.05  # a coefficient of variation above this marks a row `noisy`


def summarize(times):
    """min, median, mean, sample stdev, max and the coefficient of variation of a list of seconds."""
    if not times:
        raise ValueError("no timings")
    mean = statistics.fmean(times)
    stdev = statistics.stdev(times) if len(times) > 1 else 0.0
    return {
        "n": len(times),
        "min": min(times),
        "median": statistics.median(times),
        "mean": mean,
        "stdev": stdev,
        "max": max(times),
        "cv": stdev / mean if mean > 0 else None,
    }


def is_noisy(summary):
    cv = summary["cv"]
    return cv is not None and cv > NOISY_CV


def mb_per_s(nbytes, seconds):
    """Megabytes (10**6 bytes) per second, or None when no time was measured."""
    return nbytes / seconds / 1_000_000 if seconds > 0 else None
