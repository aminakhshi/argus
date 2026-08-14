"""Computational modeling: Q-learning and logistic choice regression.

Provides model-fitting functions for reinforcement learning and
choice-history analysis.  Replaces Matlab ``Trial.fit_BEHmodel()``
and ``Trial.computeLogitRegression_symmetricRew()``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize


# ---------------------------------------------------------------------------
# Q-learning
# ---------------------------------------------------------------------------


def fit_qlearning(
    choices: np.ndarray,
    rewards: np.ndarray,
    n_actions: int = 2,
    bounds: dict | None = None,
) -> dict:
    """Fit a Q-learning model with softmax action selection.

    Q-update: ``Q[a] += alpha * (reward - Q[a])``
    Choice probability: ``P(a) = exp(beta * Q[a]) / sum(exp(beta * Q))``

    Replaces Matlab ``Trial.fit_BEHmodel()`` with GODLIKE optimizer.

    Parameters
    ----------
    choices : array-like
        Action indices (0 or 1) per trial.
    rewards : array-like
        Binary reward (0 or 1) per trial.
    n_actions : int, optional
        Number of actions (default 2).
    bounds : dict or None, optional
        Parameter bounds.  Keys: ``alpha`` (learning rate, default [0, 1]),
        ``beta`` (inverse temperature, default [0, 20]).

    Returns
    -------
    dict
        * ``alpha``                -- Fitted learning rate.
        * ``beta``                 -- Fitted inverse temperature.
        * ``log_likelihood``       -- Log-likelihood at best fit.
        * ``bic``                  -- Bayesian Information Criterion.
        * ``q_values``             -- Q-value trajectories (n_trials × n_actions).
        * ``choice_probabilities`` -- P(chosen action) per trial.
        * ``accuracy``             -- Fraction of trials where model's
                                     most-likely action matches actual choice.
    """
    choices = np.asarray(choices, dtype=int)
    rewards = np.asarray(rewards, dtype=float)
    n_trials = len(choices)

    if bounds is None:
        bounds = {}
    alpha_bounds = bounds.get("alpha", (0.0, 1.0))
    beta_bounds = bounds.get("beta", (0.0, 20.0))

    def _neg_log_likelihood(params):
        alpha, beta = params
        Q = np.zeros(n_actions)
        nll = 0.0
        for t in range(n_trials):
            # Softmax
            exp_q = np.exp(np.clip(beta * Q, -500, 500))
            probs = exp_q / exp_q.sum()
            nll -= np.log(max(probs[choices[t]], 1e-12))
            # Q-update
            Q[choices[t]] += alpha * (rewards[t] - Q[choices[t]])
        return nll

    # Multi-start optimization
    best_result = None
    best_nll = np.inf
    rng = np.random.default_rng(42)
    for _ in range(10):
        x0 = [
            rng.uniform(*alpha_bounds),
            rng.uniform(*beta_bounds),
        ]
        res = minimize(
            _neg_log_likelihood, x0,
            method="L-BFGS-B",
            bounds=[alpha_bounds, beta_bounds],
        )
        if res.fun < best_nll:
            best_nll = res.fun
            best_result = res

    alpha_fit, beta_fit = best_result.x
    ll = -best_nll
    bic = 2 * np.log(n_trials) * 2 - 2 * ll  # k=2 parameters

    # Reconstruct Q-values and choice probabilities
    Q_traj = np.zeros((n_trials, n_actions))
    choice_probs = np.zeros(n_trials)
    Q = np.zeros(n_actions)
    correct = 0

    for t in range(n_trials):
        Q_traj[t] = Q.copy()
        exp_q = np.exp(np.clip(beta_fit * Q, -500, 500))
        probs = exp_q / exp_q.sum()
        choice_probs[t] = probs[choices[t]]
        if np.argmax(probs) == choices[t]:
            correct += 1
        Q[choices[t]] += alpha_fit * (rewards[t] - Q[choices[t]])

    return {
        "alpha": float(alpha_fit),
        "beta": float(beta_fit),
        "log_likelihood": float(ll),
        "bic": float(bic),
        "q_values": Q_traj,
        "choice_probabilities": choice_probs,
        "accuracy": correct / n_trials if n_trials > 0 else 0.0,
    }


# ---------------------------------------------------------------------------
# Logistic choice regression
# ---------------------------------------------------------------------------


def logistic_choice_regression(
    df: pd.DataFrame,
    n_back: int = 5,
    session_col: str = "session_id",
) -> pd.DataFrame:
    """Logistic regression of stay/switch on past choices and rewards.

    Target: stay (1) vs switch (0) from previous trial.
    Features: past n choices (stay/switch ±1) and past n rewards (correct/wrong ±1).

    Replaces Matlab ``Trial.computeLogitRegression_symmetricRew()``.

    Parameters
    ----------
    df : pd.DataFrame
        Must contain ``session_id``, ``well_id``, ``error_flg``.
    n_back : int, optional
        Number of past trials to include (default 5).
    session_col : str, optional
        Session identifier column.

    Returns
    -------
    pd.DataFrame
        Columns: ``["predictor", "coefficient", "se", "z_stat", "p_value"]``.
    """
    import statsmodels.api as sm

    # Build stay/switch and reward coding
    stay = pd.Series(np.nan, index=df.index, dtype=float)
    reward = pd.Series(np.nan, index=df.index, dtype=float)

    for _, grp in df.groupby(session_col, sort=False):
        prev_choice = grp["well_id"].shift(1)
        s = (grp["well_id"] == prev_choice).astype(float)
        s.iloc[0] = np.nan
        stay.loc[grp.index] = s

        # Reward: 1 if correct, -1 if error
        r = np.where(grp["error_flg"] == 0, 1.0, -1.0)
        reward.loc[grp.index] = r

    # Build lagged features. Shift WITHIN session so a trial's lag window never
    # reaches back into the previous session (WSLS/history must not cross session
    # boundaries). Equivalent to the old whole-frame shift on current data — the
    # joint-valid mask already dropped boundary-straddling rows — but robust if
    # that mask is ever relaxed or the lag/back logic diverges.
    features = {}
    _session = df[session_col]
    for lag in range(1, n_back + 1):
        # Stay/switch coded as ±1: stay=1, switch=-1
        stay_coded = stay * 2 - 1  # 0→-1, 1→1
        features[f"choice_lag{lag}"] = stay_coded.groupby(_session, sort=False).shift(lag)
        features[f"reward_lag{lag}"] = reward.groupby(_session, sort=False).shift(lag)

    X = pd.DataFrame(features, index=df.index)
    y = stay

    # Drop NaN rows
    valid = X.notna().all(axis=1) & y.notna()
    X_valid = X[valid].values
    y_valid = y[valid].values

    if len(y_valid) < 2 * n_back + 1:
        # Not enough data
        rows = []
        for col in X.columns:
            rows.append({
                "predictor": col,
                "coefficient": float("nan"),
                "se": float("nan"),
                "z_stat": float("nan"),
                "p_value": float("nan"),
            })
        return pd.DataFrame(rows)

    X_const = sm.add_constant(X_valid)
    model = sm.Logit(y_valid, X_const)
    try:
        result = model.fit(disp=0, maxiter=100)
    except Exception:
        rows = []
        for col in X.columns:
            rows.append({
                "predictor": col,
                "coefficient": float("nan"),
                "se": float("nan"),
                "z_stat": float("nan"),
                "p_value": float("nan"),
            })
        return pd.DataFrame(rows)

    rows = []
    names = ["const"] + list(X.columns)
    for i, name in enumerate(names):
        rows.append({
            "predictor": name,
            "coefficient": float(result.params[i]),
            "se": float(result.bse[i]),
            "z_stat": float(result.tvalues[i]),
            "p_value": float(result.pvalues[i]),
        })

    return pd.DataFrame(rows)
