"""Statistical testing for photometry epoch data.

Covers four analysis patterns from the supervisor's requirements:

6a  :func:`test_event_vs_baseline` — event window vs baseline window
6b  :func:`test_trial_types` — win vs loss (or any trial split)
6c  :func:`anova_epoch_binned` — time-binned RM-ANOVA
6d  :func:`test_between_groups` — between-group comparison on subject summaries

Plus the core :func:`cluster_permutation_test` engine for timepoint-by-timepoint
comparisons with multiple-comparison correction.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats as sp_stats

from photometry_analysis.epochs import EpochData


# ---------------------------------------------------------------------------
# 6a — Event window vs baseline
# ---------------------------------------------------------------------------

def test_event_vs_baseline(
    epoch_data: EpochData,
    event_window: tuple[float, float],
    baseline_window: tuple[float, float] | None = None,
    method: str = "paired_t",
) -> dict:
    """Test whether signal in an event window differs from baseline.

    Computes the mean signal per trial in each window, then runs a
    paired test across trials.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs.
    event_window : tuple of (float, float)
        ``(start_s, end_s)`` relative to event for the test window.
    baseline_window : tuple of (float, float), optional
        ``(start_s, end_s)`` for baseline. If ``None``, uses the
        epoch's pre-event period as defined during extraction.
        Default picks the first quarter of the epoch time range.
    method : str
        ``"paired_t"`` for paired t-test (default) or ``"wilcoxon"``
        for Wilcoxon signed-rank test.

    Returns
    -------
    dict
        ``t_stat`` or ``w_stat`` : float — test statistic.
        ``p_value`` : float
        ``effect_size`` : float — Cohen's d for paired_t, r for wilcoxon.
        ``n`` : int — number of trials.
        ``event_mean`` : float — grand mean in event window.
        ``baseline_mean`` : float — grand mean in baseline window.
        ``ci_95`` : tuple — 95% CI of the mean difference.
    """
    time = epoch_data.time
    epochs = epoch_data.epochs

    # Event window means per trial
    evt_mask = (time >= event_window[0]) & (time <= event_window[1])
    evt_means = np.mean(epochs[:, evt_mask], axis=1)

    # Baseline window means per trial
    if baseline_window is None:
        t_range = time[-1] - time[0]
        baseline_window = (time[0], time[0] + t_range * 0.25)

    bl_mask = (time >= baseline_window[0]) & (time <= baseline_window[1])
    bl_means = np.mean(epochs[:, bl_mask], axis=1)

    n = len(evt_means)
    diff = evt_means - bl_means
    mean_diff = np.mean(diff)
    se_diff = np.std(diff, ddof=1) / np.sqrt(n)

    if method == "paired_t":
        t_stat, p_value = sp_stats.ttest_rel(evt_means, bl_means)
        effect_size = mean_diff / np.std(diff, ddof=1) if np.std(diff, ddof=1) > 0 else 0.0
        ci_95 = (mean_diff - 1.96 * se_diff, mean_diff + 1.96 * se_diff)
        return {
            "t_stat": float(t_stat),
            "p_value": float(p_value),
            "effect_size": float(effect_size),
            "n": n,
            "event_mean": float(np.mean(evt_means)),
            "baseline_mean": float(np.mean(bl_means)),
            "ci_95": ci_95,
        }

    elif method == "wilcoxon":
        # Filter zero differences (Wilcoxon cannot handle them)
        nonzero = diff[diff != 0]
        if len(nonzero) < 10:
            return {
                "w_stat": np.nan, "p_value": np.nan, "effect_size": np.nan,
                "n": n, "event_mean": float(np.mean(evt_means)),
                "baseline_mean": float(np.mean(bl_means)),
                "ci_95": (np.nan, np.nan),
            }
        w_stat, p_value = sp_stats.wilcoxon(nonzero)
        effect_size = float(w_stat / (len(nonzero) * (len(nonzero) + 1) / 2))
        ci_95 = (mean_diff - 1.96 * se_diff, mean_diff + 1.96 * se_diff)
        return {
            "w_stat": float(w_stat),
            "p_value": float(p_value),
            "effect_size": effect_size,
            "n": n,
            "event_mean": float(np.mean(evt_means)),
            "baseline_mean": float(np.mean(bl_means)),
            "ci_95": ci_95,
        }

    raise ValueError(f"Unknown method '{method}'. Use 'paired_t' or 'wilcoxon'.")


# ---------------------------------------------------------------------------
# 6b — Trial type comparison
# ---------------------------------------------------------------------------

def test_trial_types(
    epochs_a: EpochData,
    epochs_b: EpochData,
    method: str = "permutation",
    window: tuple[float, float] | None = None,
    n_perms: int = 1000,
    threshold: float = 0.05,
) -> dict:
    """Compare two trial types (e.g. win vs loss).

    Parameters
    ----------
    epochs_a, epochs_b : EpochData
        Two groups of epochs to compare.
    method : str
        - ``"permutation"``: cluster-based permutation test on the
          full time course. Returns significant time clusters.
        - ``"t_test"``: mean-in-window comparison (requires *window*).
    window : tuple of (float, float), optional
        Time window for mean comparison. Required for ``"t_test"``
        method. Ignored for ``"permutation"``.
    n_perms : int
        Number of permutations. Default 1000.
    threshold : float
        Cluster-forming threshold (p-value). Default 0.05.

    Returns
    -------
    dict
        For ``"permutation"``:
            ``clusters``, ``p_values``, ``significant_times``,
            ``t_values``, ``time``.
        For ``"t_test"``:
            ``t_stat``, ``p_value``, ``mean_a``, ``mean_b``,
            ``effect_size``, ``n_a``, ``n_b``.
    """
    if method == "permutation":
        result = cluster_permutation_test(
            epochs_a.epochs, epochs_b.epochs,
            n_perms=n_perms, threshold=threshold,
        )
        result["time"] = epochs_a.time
        # Boolean mask of significant timepoints
        sig_mask = np.zeros(len(epochs_a.time), dtype=bool)
        for cluster, p in zip(result["clusters"], result["p_values"]):
            if p < 0.05:
                sig_mask[cluster[0]:cluster[1]] = True
        result["significant_times"] = epochs_a.time[sig_mask]
        return result

    elif method == "t_test":
        if window is None:
            raise ValueError("'window' is required for t_test method.")
        time = epochs_a.time
        mask = (time >= window[0]) & (time <= window[1])
        means_a = np.mean(epochs_a.epochs[:, mask], axis=1)
        means_b = np.mean(epochs_b.epochs[:, mask], axis=1)

        t_stat, p_value = sp_stats.ttest_ind(means_a, means_b)
        pooled_std = np.sqrt(
            (np.var(means_a, ddof=1) + np.var(means_b, ddof=1)) / 2
        )
        effect_size = (np.mean(means_a) - np.mean(means_b)) / pooled_std if pooled_std > 0 else 0.0

        return {
            "t_stat": float(t_stat),
            "p_value": float(p_value),
            "mean_a": float(np.mean(means_a)),
            "mean_b": float(np.mean(means_b)),
            "effect_size": float(effect_size),
            "n_a": len(means_a),
            "n_b": len(means_b),
        }

    raise ValueError(f"Unknown method '{method}'. Use 'permutation' or 't_test'.")


# ---------------------------------------------------------------------------
# Cluster permutation test engine
# ---------------------------------------------------------------------------

def cluster_permutation_test(
    data_a: np.ndarray,
    data_b: np.ndarray,
    n_perms: int = 1000,
    threshold: float = 0.05,
) -> dict:
    """Cluster-based permutation test for timepoint-by-timepoint comparison.

    Parameters
    ----------
    data_a, data_b : ndarray
        2-D arrays of shape ``(n_trials, n_timepoints)``.
    n_perms : int
        Number of permutations. Default 1000.
    threshold : float
        Cluster-forming threshold (uncorrected p-value per timepoint).
        Default 0.05.

    Returns
    -------
    dict
        ``clusters`` : list of (start_idx, end_idx) tuples.
        ``p_values`` : list of corrected p-values per cluster.
        ``t_values`` : ndarray of t-statistics per timepoint.
    """
    n_a = data_a.shape[0]
    n_b = data_b.shape[0]
    n_total = n_a + n_b
    n_time = data_a.shape[1]

    combined = np.vstack([data_a, data_b])

    # Observed t-statistics per timepoint
    t_obs = _ttest_per_timepoint(data_a, data_b)

    # Threshold for cluster formation
    t_crit = sp_stats.t.ppf(1 - threshold / 2, df=n_total - 2)

    # Find observed clusters
    obs_clusters = _find_clusters(t_obs, t_crit)
    obs_cluster_stats = [np.sum(np.abs(t_obs[c[0]:c[1]])) for c in obs_clusters]

    # Permutation distribution of maximum cluster statistic
    rng = np.random.default_rng(42)
    max_cluster_stats = np.zeros(n_perms)

    for i in range(n_perms):
        perm_idx = rng.permutation(n_total)
        perm_a = combined[perm_idx[:n_a]]
        perm_b = combined[perm_idx[n_a:]]

        t_perm = _ttest_per_timepoint(perm_a, perm_b)
        perm_clusters = _find_clusters(t_perm, t_crit)

        if perm_clusters:
            max_cluster_stats[i] = max(
                np.sum(np.abs(t_perm[c[0]:c[1]])) for c in perm_clusters
            )

    # Compute p-values for each observed cluster
    p_values = []
    for stat in obs_cluster_stats:
        p = np.mean(max_cluster_stats >= stat)
        p_values.append(float(p))

    return {
        "clusters": obs_clusters,
        "p_values": p_values,
        "t_values": t_obs,
    }


# ---------------------------------------------------------------------------
# 6c — ANOVA on binned peri-event data
# ---------------------------------------------------------------------------

def anova_epoch_binned(
    epoch_data: EpochData,
    time_bins: list[tuple[float, float]],
    factors: list[str],
    subject_col: str = "animal_id",
    between: str | None = None,
) -> dict:
    """Repeated-measures ANOVA on time-binned epoch data.

    Bins the peri-event window, computes mean signal per bin per
    subject, then runs RM-ANOVA with one or more within-subject factors.

    Parameters
    ----------
    epoch_data : EpochData
        Input epochs (typically from :func:`~photometry_analysis.epochs.concat_epochs`).
    time_bins : list of (float, float)
        Time bin edges as ``(start_s, end_s)`` tuples.
    factors : list of str
        Within-subject factor column(s) in ``trial_info``
        (e.g. ``["outcome"]``).
    subject_col : str
        Subject identifier column. Default ``"animal_id"``.
    between : str, optional
        Between-subject factor column (for mixed designs).

    Returns
    -------
    dict
        ``anova_table`` : DataFrame — ANOVA results from pingouin.
        ``post_hoc`` : DataFrame or None — pairwise comparisons if
        significant.
        ``binned_means`` : DataFrame — per-subject binned means used
        for the ANOVA.
    """
    import pingouin as pg

    time = epoch_data.time
    epochs = epoch_data.epochs
    info = epoch_data.trial_info

    # Compute mean signal per trial per time bin
    rows = []
    for trial_idx in range(len(epochs)):
        trial_row = info.iloc[trial_idx].to_dict()
        for bin_idx, (t_start, t_end) in enumerate(time_bins):
            mask = (time >= t_start) & (time <= t_end)
            mean_val = np.mean(epochs[trial_idx, mask])
            row = {**trial_row, "time_bin": bin_idx, "signal_mean": mean_val}
            rows.append(row)

    binned_df = pd.DataFrame(rows)

    # Average within subject x factor x bin
    group_cols = [subject_col] + factors + ["time_bin"]
    if between and between not in group_cols:
        group_cols.append(between)

    subject_means = (
        binned_df.groupby(group_cols, as_index=False)["signal_mean"]
        .mean()
    )

    # Build within-subject factors list (including time_bin)
    within = factors + ["time_bin"]

    # Run RM-ANOVA
    try:
        aov = pg.rm_anova(
            data=subject_means,
            dv="signal_mean",
            within=within,
            subject=subject_col,
            detailed=True,
        )
    except Exception as e:
        return {
            "anova_table": None,
            "post_hoc": None,
            "binned_means": subject_means,
            "error": str(e),
        }

    # Post-hoc if any effect is significant
    post_hoc = None
    # Column name varies across pingouin versions (p-unc vs p_unc)
    p_col = "p_unc" if "p_unc" in aov.columns else "p-unc"
    if (aov[p_col] < 0.05).any():
        try:
            post_hoc = pg.pairwise_tests(
                data=subject_means,
                dv="signal_mean",
                within=within,
                subject=subject_col,
            )
        except Exception:
            pass

    return {
        "anova_table": aov,
        "post_hoc": post_hoc,
        "binned_means": subject_means,
    }


# ---------------------------------------------------------------------------
# 6d — Between-group comparison
# ---------------------------------------------------------------------------

def test_between_groups(
    summary_a: pd.DataFrame,
    summary_b: pd.DataFrame,
    metric_col: str,
    method: str = "t_test",
) -> dict:
    """Compare a metric between two groups of animals.

    Parameters
    ----------
    summary_a, summary_b : DataFrame
        Per-subject summaries for each group. Must contain *metric_col*.
    metric_col : str
        Column to compare.
    method : str
        ``"t_test"`` for independent t-test (default) or
        ``"mann_whitney"`` for Mann-Whitney U test.

    Returns
    -------
    dict
        ``t_stat`` or ``u_stat`` : float — test statistic.
        ``p_value`` : float
        ``effect_size`` : float — Cohen's d or rank-biserial r.
        ``group_means`` : tuple — (mean_a, mean_b).
        ``group_sems`` : tuple — (sem_a, sem_b).
        ``n_a``, ``n_b`` : int
    """
    vals_a = summary_a[metric_col].dropna().values
    vals_b = summary_b[metric_col].dropna().values
    n_a, n_b = len(vals_a), len(vals_b)

    mean_a, mean_b = np.mean(vals_a), np.mean(vals_b)
    sem_a = np.std(vals_a, ddof=1) / np.sqrt(n_a) if n_a > 1 else 0.0
    sem_b = np.std(vals_b, ddof=1) / np.sqrt(n_b) if n_b > 1 else 0.0

    if method == "t_test":
        t_stat, p_value = sp_stats.ttest_ind(vals_a, vals_b)
        pooled_std = np.sqrt(
            ((n_a - 1) * np.var(vals_a, ddof=1) + (n_b - 1) * np.var(vals_b, ddof=1))
            / (n_a + n_b - 2)
        )
        effect_size = (mean_a - mean_b) / pooled_std if pooled_std > 0 else 0.0
        return {
            "t_stat": float(t_stat),
            "p_value": float(p_value),
            "effect_size": float(effect_size),
            "group_means": (float(mean_a), float(mean_b)),
            "group_sems": (float(sem_a), float(sem_b)),
            "n_a": n_a, "n_b": n_b,
        }

    elif method == "mann_whitney":
        u_stat, p_value = sp_stats.mannwhitneyu(vals_a, vals_b, alternative="two-sided")
        # Rank-biserial correlation as effect size
        effect_size = 1 - (2 * u_stat) / (n_a * n_b)
        return {
            "u_stat": float(u_stat),
            "p_value": float(p_value),
            "effect_size": float(effect_size),
            "group_means": (float(mean_a), float(mean_b)),
            "group_sems": (float(sem_a), float(sem_b)),
            "n_a": n_a, "n_b": n_b,
        }

    raise ValueError(f"Unknown method '{method}'. Use 't_test' or 'mann_whitney'.")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _ttest_per_timepoint(data_a: np.ndarray, data_b: np.ndarray) -> np.ndarray:
    """Compute independent t-statistic at each timepoint."""
    n_a = data_a.shape[0]
    n_b = data_b.shape[0]

    mean_a = np.mean(data_a, axis=0)
    mean_b = np.mean(data_b, axis=0)
    var_a = np.var(data_a, axis=0, ddof=1)
    var_b = np.var(data_b, axis=0, ddof=1)

    se = np.sqrt(var_a / n_a + var_b / n_b)
    se[se == 0] = 1e-12  # avoid division by zero
    return (mean_a - mean_b) / se


def _find_clusters(t_values: np.ndarray, t_crit: float) -> list[tuple[int, int]]:
    """Find contiguous clusters of supra-threshold t-values."""
    above = np.abs(t_values) > t_crit
    clusters = []

    in_cluster = False
    start = 0

    for i in range(len(above)):
        if above[i] and not in_cluster:
            start = i
            in_cluster = True
        elif not above[i] and in_cluster:
            clusters.append((start, i))
            in_cluster = False

    if in_cluster:
        clusters.append((start, len(above)))

    return clusters
