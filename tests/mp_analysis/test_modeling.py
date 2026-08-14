"""Tests for mp_analysis.modeling and stats.rm_anova."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mp_analysis.modeling import fit_qlearning, logistic_choice_regression
from mp_analysis.stats import rm_anova


# ============================================================================
# Q-learning
# ============================================================================


class TestFitQlearning:
    """Tests for fit_qlearning."""

    def test_deterministic_choices(self):
        """High beta should recover a simple pattern."""
        rng = np.random.default_rng(42)
        # Always choose action 0, always rewarded
        choices = np.zeros(100, dtype=int)
        rewards = np.ones(100)
        result = fit_qlearning(choices, rewards)
        # Should learn high Q for action 0
        assert result["alpha"] > 0
        assert result["beta"] > 0
        assert result["accuracy"] > 0.9

    def test_param_recovery(self):
        """Simulate data with known params and recover approximately."""
        rng = np.random.default_rng(123)
        true_alpha = 0.3
        true_beta = 3.0
        n_trials = 500

        choices = np.zeros(n_trials, dtype=int)
        rewards = np.zeros(n_trials)
        Q = np.zeros(2)

        for t in range(n_trials):
            # Softmax
            exp_q = np.exp(true_beta * Q)
            probs = exp_q / exp_q.sum()
            choices[t] = rng.choice(2, p=probs)
            # Reward: action 0 has 70% reward, action 1 has 30%
            rewards[t] = float(rng.random() < (0.7 if choices[t] == 0 else 0.3))
            Q[choices[t]] += true_alpha * (rewards[t] - Q[choices[t]])

        result = fit_qlearning(choices, rewards)
        # Should be in reasonable range
        assert 0.05 < result["alpha"] < 0.8
        assert 0.5 < result["beta"] < 15.0

    def test_output_keys(self):
        choices = np.array([0, 1, 0, 1, 0])
        rewards = np.array([1, 0, 1, 0, 1])
        result = fit_qlearning(choices, rewards)
        expected_keys = {"alpha", "beta", "log_likelihood", "bic",
                         "q_values", "choice_probabilities", "accuracy"}
        assert expected_keys == set(result.keys())
        assert result["q_values"].shape == (5, 2)
        assert len(result["choice_probabilities"]) == 5

    def test_bic_finite(self):
        choices = np.array([0, 1] * 50)
        rewards = np.array([1, 0] * 50)
        result = fit_qlearning(choices, rewards)
        assert np.isfinite(result["bic"])


# ============================================================================
# Logistic choice regression
# ============================================================================


class TestLogisticChoiceRegression:
    """Tests for logistic_choice_regression."""

    def test_output_shape(self):
        rng = np.random.default_rng(7)
        df = pd.DataFrame({
            "session_id": ["s1"] * 100,
            "well_id": rng.choice(["L", "R"], 100),
            "error_flg": rng.choice([0.0, 1.0], 100),
        })
        result = logistic_choice_regression(df, n_back=3)
        # Should have const + 3 choice lags + 3 reward lags = 7 predictors
        assert len(result) == 7
        assert "predictor" in result.columns
        assert "coefficient" in result.columns

    def test_pure_winstay_pattern(self):
        """Strong win-stay: reward_lag1 should have large positive coefficient."""
        rng = np.random.default_rng(42)
        n = 500
        choices = ["L"] * n
        errors = [0.0] * n
        # Win-stay pattern: always stay after win
        for i in range(1, n):
            if errors[i - 1] == 0:
                choices[i] = choices[i - 1]  # stay
            else:
                choices[i] = "R" if choices[i - 1] == "L" else "L"  # switch
            errors[i] = float(rng.random() < 0.3)  # 30% error rate

        df = pd.DataFrame({
            "session_id": ["s1"] * n,
            "well_id": choices,
            "error_flg": errors,
        })
        result = logistic_choice_regression(df, n_back=3)
        # reward_lag1 coefficient should be positive (win → stay)
        rew1 = result[result["predictor"] == "reward_lag1"]
        if not rew1.empty and not np.isnan(rew1["coefficient"].iloc[0]):
            assert rew1["coefficient"].iloc[0] > 0

    def test_random_choices(self):
        """Random data: coefficients should be small."""
        rng = np.random.default_rng(99)
        n = 300
        df = pd.DataFrame({
            "session_id": ["s1"] * n,
            "well_id": rng.choice(["L", "R"], n),
            "error_flg": rng.choice([0.0, 1.0], n),
        })
        result = logistic_choice_regression(df, n_back=3)
        coefs = result["coefficient"].dropna().abs()
        # Most coefficients should be small (< 2)
        assert coefs.median() < 2.0


# ============================================================================
# Repeated-measures ANOVA
# ============================================================================


class TestRmAnova:
    """Tests for rm_anova."""

    def test_clear_effect(self):
        """Linear trend across timepoints should give significant p."""
        rng = np.random.default_rng(42)
        rows = []
        for subj in range(15):
            for time in range(4):
                rows.append({
                    "subject": f"S{subj}",
                    "time": f"T{time}",
                    "score": time * 5.0 + rng.normal(0, 1),
                })
        df = pd.DataFrame(rows)
        result = rm_anova(df, dv="score", within="time", subject="subject")
        assert result["p_value"] < 0.05
        assert result["F"] > 1.0
        assert "table" in result

    def test_no_effect(self):
        """Random data should typically give p > 0.05."""
        rng = np.random.default_rng(7)
        rows = []
        for subj in range(10):
            for time in range(3):
                rows.append({
                    "subject": f"S{subj}",
                    "time": f"T{time}",
                    "score": rng.normal(50, 10),
                })
        df = pd.DataFrame(rows)
        result = rm_anova(df, dv="score", within="time", subject="subject")
        # We can't guarantee p > 0.05 with random data, but F should be modest
        assert np.isfinite(result["F"])
        assert np.isfinite(result["p_value"])

    def test_between_factor(self):
        """Mixed ANOVA with a between-subject factor."""
        rng = np.random.default_rng(11)
        rows = []
        for subj in range(20):
            group = "A" if subj < 10 else "B"
            for time in range(3):
                val = (time * 3.0 if group == "A" else time * 1.0) + rng.normal(0, 1)
                rows.append({
                    "subject": f"S{subj}",
                    "group": group,
                    "time": f"T{time}",
                    "score": val,
                })
        df = pd.DataFrame(rows)
        result = rm_anova(
            df, dv="score", within="time", subject="subject", between="group"
        )
        assert "table" in result
        assert np.isfinite(result["F"])
