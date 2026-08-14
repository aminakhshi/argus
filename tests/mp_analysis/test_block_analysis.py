"""Tests for mp_analysis.block_analysis module."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mp_analysis.block_analysis import (
    add_block_trial_index,
    high_value_well,
    low_effort_choice,
    set_block_by_magnitude,
    set_block_by_probability,
    set_block_gonogo,
    stim_previous_trial,
)


class TestSetBlockByProbability:
    """Tests for set_block_by_probability."""

    def test_single_block(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "L_reward_id": [80, 80, 80, 80],
            "R_reward_id": [20, 20, 20, 20],
        })
        result = set_block_by_probability(df)
        assert (result["block_id"] == 1).all()

    def test_block_transition(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 6,
            "L_reward_id": [80, 80, 80, 20, 20, 20],
            "R_reward_id": [20, 20, 20, 80, 80, 80],
        })
        result = set_block_by_probability(df)
        assert result["block_id"].iloc[0] == 1
        assert result["block_id"].iloc[3] == 2

    def test_symmetric_collapse(self):
        """80/20 and 20/80 should have the same block_type label."""
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "L_reward_id": [80, 80, 20, 20],
            "R_reward_id": [20, 20, 80, 80],
        })
        result = set_block_by_probability(df)
        # Both should have same block_type (sorted pair)
        assert result["block_type"].iloc[0] == result["block_type"].iloc[2]

    def test_missing_columns(self):
        df = pd.DataFrame({"session_id": ["s1"], "x": [1]})
        result = set_block_by_probability(df)
        assert np.isnan(result["block_id"].iloc[0])


class TestSetBlockByMagnitude:
    """Tests for set_block_by_magnitude."""

    def test_big_r_big_l_neutral(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 6,
            "L_reward_num": [1, 1, 3, 3, 2, 2],
            "R_reward_num": [3, 3, 1, 1, 2, 2],
        })
        result = set_block_by_magnitude(df)
        assert result["block_type"].iloc[0] == "Big_R"
        assert result["block_type"].iloc[2] == "Big_L"
        assert result["block_type"].iloc[4] == "N"

    def test_min_trials_filter(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "L_reward_num": [1, 3, 3, 3, 3],
            "R_reward_num": [3, 1, 1, 1, 1],
        })
        result = set_block_by_magnitude(df, min_trials=2)
        # First block (1 trial) should be filtered out
        assert np.isnan(result["block_id"].iloc[0])
        # Second block (4 trials) should remain
        assert result["block_id"].iloc[1] == 2


class TestSetBlockGoNogo:
    """Tests for set_block_gonogo."""

    def test_basic(self):
        df = pd.DataFrame({
            "L_reward_num": [1, 0, 1],
            "R_reward_num": [1, 0, 0],
        })
        result = set_block_gonogo(df)
        assert result["gonogo"].iloc[0] == "go"
        assert result["gonogo"].iloc[1] == "nogo"
        assert result["gonogo"].iloc[2] == "go"


class TestAddBlockTrialIndex:
    """Tests for add_block_trial_index."""

    def test_basic(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 5,
            "block_id": [1, 1, 1, 2, 2],
        })
        result = add_block_trial_index(df)
        assert list(result["block_trial_idx"]) == [1, 2, 3, 1, 2]


class TestHighValueWell:
    """Tests for high_value_well."""

    def test_basic(self):
        df = pd.DataFrame({
            "L_reward_num": [3, 1, 2],
            "R_reward_num": [1, 3, 2],
        })
        result = high_value_well(df)
        assert result["high_value_well"].iloc[0] == "L"
        assert result["high_value_well"].iloc[1] == "R"
        # Equal → NaN
        assert pd.isna(result["high_value_well"].iloc[2])


class TestLowEffortChoice:
    """Tests for low_effort_choice."""

    def test_basic(self):
        df = pd.DataFrame({
            "condition": ["maze_easy", "maze_easy", "maze_hard"],
            "well_id": ["L", "R", "L"],
        })
        result = low_effort_choice(df, {"maze_easy": "L"})
        assert result["low_effort_choice"].iloc[0] == 1.0
        assert result["low_effort_choice"].iloc[1] == 0.0
        # maze_hard not in map → NaN
        assert np.isnan(result["low_effort_choice"].iloc[2])


class TestStimPreviousTrial:
    """Tests for stim_previous_trial."""

    def test_basic(self):
        df = pd.DataFrame({
            "session_id": ["s1"] * 4,
            "reward_on_stim": [0, 1, 0, 1],
        })
        result = stim_previous_trial(df)
        assert np.isnan(result["stim_prev_trial"].iloc[0])
        assert result["stim_prev_trial"].iloc[1] == 0
        assert result["stim_prev_trial"].iloc[2] == 1

    def test_session_boundary(self):
        df = pd.DataFrame({
            "session_id": ["s1", "s1", "s2", "s2"],
            "reward_on_stim": [1, 0, 1, 0],
        })
        result = stim_previous_trial(df)
        # First trial of s2 should be NaN (session boundary)
        assert np.isnan(result["stim_prev_trial"].iloc[2])
