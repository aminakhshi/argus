%% export_new_functions.m
%
% Run this in Matlab to export reference values for newly-ported functions.
% Saves CSV files to validation/matlab_output/ that the Python comparison
% script reads (tests/test_crossval_new.py).
%
% Before running:
%   - cd to the project root (the `argus/` folder; was previously
%     named `mp-ai-analysis/` before the rename)
%   - addpath('matlab_reference/Functions')
%   - Make sure data is accessible from the current folder
%
% This script exports reference values for:
%   1. WSLS BasedOnOutOfTrialResp variant
%   2. Per-subject ITI regression coefficients
%   3. ITI regression with confidence bands
%   4. AUC comparison (sum method)
%   5. IT-mediated effect decomposition (comp_DiffParamITI)
%   6. Logistic choice regression
%   7. Extended derived fields (test_day_idx, consec_trial, etc.)
%   8. Cross-prediction (testOfFit)

%% Setup
% External Matlab toolbox path — adjust to wherever this lives on your machine.
addpath('/Users/navid/Documents/Aaron Lab/Matlab/2017_6_1_FromPC_ProbForkedFromMac');
% Project-relative data path (cd to the project root before running).
path = fullfile(pwd, 'data');
outdir = 'validation/matlab_output';

if ~exist(outdir, 'dir'); mkdir(outdir); end

%% Load data (same setup as export_matlab_values.m)
registry = AnimalRegistry;
ses = loadBEH(path, '-r', '-fpattern', '_2024_05_', '-registry', registry);

ses.removeTrialsWithEmptyField('Well_id');
ses.setDrugLabelsByDate('2024-05-16', 'clon');
ses.setDrugLabelsByDate('2024-05-19', 'clon');
ses.setDrugLabelsByDate('2024-05-13', 'none');
ses.setDrugLabelsByDate('2024-05-14', 'none');
ses.setDrugLabelsByDate('2024-05-17', 'none');
ses.setDrugLabelsByDate('2024-05-20', 'none');

minNumTr = 80;
sesOK = ses([ses.NumTrials] > minNumTr);
AllTR = sesOK.getTrials();
AllTR.setConsecutiveTrialsAndTestDays;
AllTR_l = AllTR([AllTR.Rewarded_well] ~= 'E');

AllTR_l.computeSessPerformance;
AllTR_l.computeNumRewards(1);
AllTR_l.computeRespTimeAndLicks;
AllTR_l.computeResponseEntropy(4);
AllTR_l.computeProbR;
AllTR_l.computeWSLS;

fprintf('Total trials: %d\n', numel(AllTR_l));
fprintf('Sessions: %d\n', numel(sesOK));


%% =========================================================================
%  TABLE 1: WSLS BasedOnOutOfTrialResp variant — trial spot check
%  Export P3316 2024-05-13, first 10 non-empty trials
%  =========================================================================
fprintf('\n--- TABLE 1: WSLS BasedOnOutOfTrialResp ---\n');

% BasedOnOutOfTrialResp fields are already computed by computeWSLS()
% (line 45) — it computes all variants in a single call (all,
% NoMultWellResp, BasedOnOutOfTrialResp).  No separate call needed.

spotTR = AllTR_l([AllTR_l.Rat_id] == 'P3316' & [AllTR_l.Date] == '2024-05-13');
nSpot = min(10, numel(spotTR));

T1_trial = nan(nSpot, 1);
T1_well = cell(nSpot, 1);
T1_error = nan(nSpot, 1);
T1_ws_outoftrial = nan(nSpot, 1);
T1_ls_outoftrial = nan(nSpot, 1);
T1_last_well = cell(nSpot, 1);

for k = 1:nSpot
    T1_trial(k) = spotTR(k).TrialInSession_indx;
    T1_well{k} = char(spotTR(k).Well_id);
    T1_error(k) = spotTR(k).Error_flg;
    T1_ws_outoftrial(k) = spotTR(k).WinStay_BasedOnOutOfTrialResp_flg;
    T1_ls_outoftrial(k) = spotTR(k).LoseSwitch_BasedOnOutOfTrialResp_flg;
    % Export the last well checked before this trial (property name in
    % Trial.m is LastWellCheckedBeforeTrial_id)
    try
        T1_last_well{k} = char(spotTR(k).LastWellCheckedBeforeTrial_id);
    catch
        T1_last_well{k} = '';
    end
end

T1 = table(T1_trial, T1_well, T1_error, T1_ws_outoftrial, T1_ls_outoftrial, ...
    T1_last_well, ...
    'VariableNames', {'trial_number', 'well_id', 'error_flg', ...
    'win_stay_outoftrial', 'lose_switch_outoftrial', 'last_well_checked'});
writetable(T1, fullfile(outdir, 'wsls_outoftrial_spot_check.csv'));
fprintf('Wrote wsls_outoftrial_spot_check.csv (%d rows)\n', nSpot);


%% =========================================================================
%  TABLE 2: Per-subject ITI regression — lose_switch (linear)
%  One row per (Rat_id, Drug) with slope + intercept + R²
%  =========================================================================
fprintf('\n--- TABLE 2: Per-subject ITI regression (lose_switch) ---\n');

TR_oneWell = AllTR_l([AllTR_l.SampledBothWellsBeforeTrial_flg] == 0);
TR_oneWell_loss = TR_oneWell(~isnan([TR_oneWell.LoseSwitch_NoMultWellResp_flg]));

bins_ls = [1:700:50000];
n_thresh_ls = 60;
max_time_ms = 11000;
x_max = log10(max_time_ms / 1000);

allDrugNom = [TR_oneWell_loss.Drug];
drugs = categories(allDrugNom);
if isempty(drugs); drugs = getlabels(allDrugNom); end
drugs = drugs(~cellfun('isempty', drugs));

allRatNom = [TR_oneWell_loss.Rat_id];
rats = categories(allRatNom);
if isempty(rats); rats = getlabels(allRatNom); end
rats = rats(~cellfun('isempty', rats));

T2_rat = {};
T2_drug = {};
T2_slope = [];
T2_intercept = [];
T2_r2 = [];
T2_n_bins = [];

for di = 1:numel(drugs)
    drug = drugs{di};
    for ri = 1:numel(rats)
        rat = rats{ri};
        trSub = TR_oneWell_loss(allDrugNom == drug & allRatNom == rat);
        if isempty(trSub); continue; end

        % Bin ITIs
        [~, indx_bin] = histc([trSub.InterTrialInterval], bins_ls);
        tmp = num2cell(indx_bin);
        [trSub.Grouped_trial_indx] = tmp{:};

        ds = makeDS('LoseSwitch_NoMultWellResp_flg', trSub, {'Grouped_trial_indx'});

        % Apply min_trials filter (use reduced threshold for per-subject)
        ds_ok = ds(ds.GroupCount > max(1, n_thresh_ls / 3), :);
        [numOK, ~] = size(ds_ok);
        if numOK < 1; continue; end

        xvals = bins_ls(str2num(char(ds_ok.Grouped_trial_indx)) + 1);
        x_log = log10(xvals ./ 1000)';
        y_vals = ds_ok.LoseSwitch_NoMultWellResp_flg;

        % Filter: 0 < x < x_max (strict)
        valid = x_log > 0 & x_log < x_max;
        x_fit = x_log(valid);
        y_fit = y_vals(valid);

        if numel(x_fit) < 4
            T2_rat{end+1,1} = rat;
            T2_drug{end+1,1} = drug;
            T2_slope(end+1,1) = NaN;
            T2_intercept(end+1,1) = NaN;
            T2_r2(end+1,1) = NaN;
            T2_n_bins(end+1,1) = numel(x_fit);
            continue;
        end

        % Linear OLS: regress(y, [ones, x]) => [intercept, slope]
        X = [ones(numel(x_fit), 1), x_fit];
        [b, ~, ~, ~, stats] = regress(y_fit, X);
        r2_val = stats(1);

        T2_rat{end+1,1} = rat;
        T2_drug{end+1,1} = drug;
        T2_slope(end+1,1) = b(2);
        T2_intercept(end+1,1) = b(1);
        T2_r2(end+1,1) = r2_val;
        T2_n_bins(end+1,1) = numel(x_fit);
    end
end

T2 = table(T2_rat, T2_drug, T2_slope, T2_intercept, T2_r2, T2_n_bins, ...
    'VariableNames', {'rat_id', 'drug', 'slope', 'intercept', 'r2', 'n_bins'});
writetable(T2, fullfile(outdir, 'iti_per_subject_ls.csv'));
fprintf('Wrote iti_per_subject_ls.csv (%d rows)\n', height(T2));


%% =========================================================================
%  TABLE 3: Per-subject ITI regression — win_stay (quadratic)
%  One row per (Rat_id, Drug) with poly coefficients + R²
%  =========================================================================
fprintf('\n--- TABLE 3: Per-subject ITI regression (win_stay) ---\n');

TR_oneWell_win = TR_oneWell(isnan([TR_oneWell.LoseSwitch_NoMultWellResp_flg]));

bins_ws = [1:1800:50000];
n_thresh_ws = 30;

allDrugNomWin = [TR_oneWell_win.Drug];
allRatNomWin = [TR_oneWell_win.Rat_id];

T3_rat = {};
T3_drug = {};
T3_coef2 = [];  % quadratic coefficient
T3_coef1 = [];  % linear coefficient
T3_coef0 = [];  % constant term
T3_r2 = [];
T3_n_bins = [];

for di = 1:numel(drugs)
    drug = drugs{di};
    for ri = 1:numel(rats)
        rat = rats{ri};
        trSub = TR_oneWell_win(allDrugNomWin == drug & allRatNomWin == rat);
        if isempty(trSub); continue; end

        [~, indx_bin] = histc([trSub.InterTrialInterval], bins_ws);
        tmp = num2cell(indx_bin);
        [trSub.Grouped_trial_indx] = tmp{:};

        ds = makeDS('WinStay_NoMultWellResp_flg', trSub, {'Grouped_trial_indx'});
        ds_ok = ds(ds.GroupCount > max(1, n_thresh_ws / 3), :);
        [numOK, ~] = size(ds_ok);
        if numOK < 1; continue; end

        xvals = bins_ws(str2num(char(ds_ok.Grouped_trial_indx)) + 1);
        x_log = log10(xvals ./ 1000)';
        y_vals = ds_ok.WinStay_NoMultWellResp_flg;
        counts = ds_ok.GroupCount;

        valid = x_log > 0 & x_log < x_max;
        x_fit = x_log(valid);
        y_fit = y_vals(valid);
        c_fit = counts(valid);

        if numel(x_fit) < 4
            T3_rat{end+1,1} = rat;
            T3_drug{end+1,1} = drug;
            T3_coef2(end+1,1) = NaN;
            T3_coef1(end+1,1) = NaN;
            T3_coef0(end+1,1) = NaN;
            T3_r2(end+1,1) = NaN;
            T3_n_bins(end+1,1) = numel(x_fit);
            continue;
        end

        % Weighted polynomial fit (poly_order=2)
        % Weight: w = n_total / 10^x  (matching Matlab fitnlm weight)
        w = c_fit ./ (10 .^ x_fit);
        p = polyfit_weighted(x_fit, y_fit, 2, w);
        % p = [a2, a1, a0]

        % Compute R² manually
        y_pred = polyval(p, x_fit);
        SS_res = sum(w .* (y_fit - y_pred).^2);
        SS_tot = sum(w .* (y_fit - mean(y_fit)).^2);
        r2_val = 1 - SS_res / SS_tot;

        T3_rat{end+1,1} = rat;
        T3_drug{end+1,1} = drug;
        T3_coef2(end+1,1) = p(1);
        T3_coef1(end+1,1) = p(2);
        T3_coef0(end+1,1) = p(3);
        T3_r2(end+1,1) = r2_val;
        T3_n_bins(end+1,1) = numel(x_fit);
    end
end

T3 = table(T3_rat, T3_drug, T3_coef2, T3_coef1, T3_coef0, T3_r2, T3_n_bins, ...
    'VariableNames', {'rat_id', 'drug', 'coef_2', 'coef_1', 'coef_0', 'r2', 'n_bins'});
writetable(T3, fullfile(outdir, 'iti_per_subject_ws.csv'));
fprintf('Wrote iti_per_subject_ws.csv (%d rows)\n', height(T3));


%% =========================================================================
%  TABLE 4: AUC comparison — lose_switch (sum method)
%  Per-subject AUC values for each condition
%  =========================================================================
fprintf('\n--- TABLE 4: AUC comparison (lose_switch, sum method) ---\n');

% Use logITIvsParam_v2 or compute_diffAUC_LogITIstruct
% We replicate the AUC computation manually to export intermediate values

T4_rat = {};
T4_drug = {};
T4_auc_sum = [];

for di = 1:numel(drugs)
    drug = drugs{di};
    for ri = 1:numel(rats)
        rat = rats{ri};
        trSub = TR_oneWell_loss(allDrugNom == drug & allRatNom == rat);
        if isempty(trSub); continue; end

        [~, indx_bin] = histc([trSub.InterTrialInterval], bins_ls);
        tmp = num2cell(indx_bin);
        [trSub.Grouped_trial_indx] = tmp{:};

        ds = makeDS('LoseSwitch_NoMultWellResp_flg', trSub, {'Grouped_trial_indx'});
        ds_ok = ds(ds.GroupCount > max(1, n_thresh_ls / 3), :);
        [numOK, ~] = size(ds_ok);
        if numOK < 1
            T4_rat{end+1,1} = rat;
            T4_drug{end+1,1} = drug;
            T4_auc_sum(end+1,1) = NaN;
            continue;
        end

        xvals = bins_ls(str2num(char(ds_ok.Grouped_trial_indx)) + 1);
        x_log = log10(xvals ./ 1000)';
        y_vals = ds_ok.LoseSwitch_NoMultWellResp_flg;

        valid_mask = x_log > 0 & x_log < x_max;
        x_fit = x_log(valid_mask);
        y_fit = y_vals(valid_mask);

        if numel(x_fit) < 4
            T4_rat{end+1,1} = rat;
            T4_drug{end+1,1} = drug;
            T4_auc_sum(end+1,1) = NaN;
            continue;
        end

        % Linear regression
        X = [ones(numel(x_fit), 1), x_fit];
        b = regress(y_fit, X);

        % Evaluate on common grid
        x_grid = linspace(0.01, x_max - 0.01, 200);
        y_grid = b(1) + b(2) * x_grid;

        % Sum method AUC (simple summation)
        auc_val = sum(y_grid);

        T4_rat{end+1,1} = rat;
        T4_drug{end+1,1} = drug;
        T4_auc_sum(end+1,1) = auc_val;
    end
end

T4 = table(T4_rat, T4_drug, T4_auc_sum, ...
    'VariableNames', {'rat_id', 'drug', 'auc_sum'});
writetable(T4, fullfile(outdir, 'auc_per_subject_ls.csv'));
fprintf('Wrote auc_per_subject_ls.csv (%d rows)\n', height(T4));


%% =========================================================================
%  TABLE 5: ITI-mediated effect — lose_switch
%  Per-subject: baseline_observed, treatment_observed, treatment_predicted
%  =========================================================================
fprintf('\n--- TABLE 5: ITI-mediated effect (lose_switch) ---\n');

% Step 1: Fit pooled baseline regression
baselineTR = TR_oneWell_loss(allDrugNom == 'none');
[~, indx_bin] = histc([baselineTR.InterTrialInterval], bins_ls);
tmp = num2cell(indx_bin);
[baselineTR.Grouped_trial_indx] = tmp{:};

ds_base = makeDS('LoseSwitch_NoMultWellResp_flg', baselineTR, {'Grouped_trial_indx'});
ds_base_ok = ds_base(ds_base.GroupCount > n_thresh_ls, :);

xvals_base = bins_ls(str2num(char(ds_base_ok.Grouped_trial_indx)) + 1);
x_base = log10(xvals_base ./ 1000)';
y_base = ds_base_ok.LoseSwitch_NoMultWellResp_flg;

valid_base = x_base > 0 & x_base < x_max;
x_base_fit = x_base(valid_base);
y_base_fit = y_base(valid_base);

X_base = [ones(numel(x_base_fit), 1), x_base_fit];
b_base = regress(y_base_fit, X_base);  % [intercept, slope]

fprintf('Baseline regression: intercept=%.6f, slope=%.6f\n', b_base(1), b_base(2));

% Step 2: Per-subject decomposition
T5_rat = {};
T5_base_obs = [];
T5_treat_obs = [];
T5_treat_pred = [];
T5_direct = [];

for ri = 1:numel(rats)
    rat = rats{ri};

    % Baseline observed mean lose_switch
    base_sub = TR_oneWell_loss(allDrugNom == 'none' & allRatNom == rat);
    if isempty(base_sub)
        T5_rat{end+1,1} = rat;
        T5_base_obs(end+1,1) = NaN;
        T5_treat_obs(end+1,1) = NaN;
        T5_treat_pred(end+1,1) = NaN;
        T5_direct(end+1,1) = NaN;
        continue;
    end
    base_mean = nanmean([base_sub.LoseSwitch_NoMultWellResp_flg]);

    % Treatment observed mean lose_switch
    treat_sub = TR_oneWell_loss(allDrugNom == 'clon' & allRatNom == rat);
    if isempty(treat_sub)
        T5_rat{end+1,1} = rat;
        T5_base_obs(end+1,1) = base_mean;
        T5_treat_obs(end+1,1) = NaN;
        T5_treat_pred(end+1,1) = NaN;
        T5_direct(end+1,1) = NaN;
        continue;
    end
    treat_mean = nanmean([treat_sub.LoseSwitch_NoMultWellResp_flg]);

    % Predicted treatment: baseline model at treatment ITIs
    treat_iti = [treat_sub.InterTrialInterval];
    treat_iti = treat_iti(~isnan(treat_iti));
    x_treat = log10(max(treat_iti, 1) ./ 1000);
    y_pred = b_base(1) + b_base(2) * x_treat;
    pred_mean = nanmean(y_pred);

    T5_rat{end+1,1} = rat;
    T5_base_obs(end+1,1) = base_mean;
    T5_treat_obs(end+1,1) = treat_mean;
    T5_treat_pred(end+1,1) = pred_mean;
    T5_direct(end+1,1) = treat_mean - pred_mean;
end

T5 = table(T5_rat, T5_base_obs, T5_treat_obs, T5_treat_pred, T5_direct, ...
    'VariableNames', {'rat_id', 'baseline_observed', 'treatment_observed', ...
    'treatment_predicted', 'direct_effect'});
writetable(T5, fullfile(outdir, 'iti_mediated_effect_ls.csv'));
fprintf('Wrote iti_mediated_effect_ls.csv (%d rows)\n', height(T5));


%% =========================================================================
%  TABLE 6: Logistic choice regression
%  Replicates computeLogitRegression_symmetricRew inline so we can capture
%  results directly (the method stores on Session via parse1d, which may
%  not propagate back to the original Trial array).
%
%  B = [const, Ypred(t-n), rew(t-n), 
%Ypred(t-n+1), rew(t-n+1), ...]
%  where Ypred = stay/switch coded ±1, rew = correct/error coded ±1.
%  =========================================================================
fprintf('\n--- TABLE 6: Logistic choice regression ---\n');

n_back = 5;
logit_sessArray = parse1d(AllTR_l, 'Ses_id');
n_logit_sess = numel(logit_sessArray);

% Predictor names: const, then alternating choice_lag/reward_lag
% mnrfit order: B = [const, Ypred(t-n), rew(t-n), ..., Ypred(t-1), rew(t-1)]
pred_names = cell(2*n_back + 1, 1);
pred_names{1} = 'const';
for lag_idx = 1:n_back
    matlab_lag = n_back - lag_idx + 1;
    pred_names{2*lag_idx} = sprintf('choice_lag%d', matlab_lag);
    pred_names{2*lag_idx + 1} = sprintf('reward_lag%d', matlab_lag);
end

T6_rat = {};
T6_date = {};
T6_drug = {};
T6_coeffs = [];
T6_accuracy = [];
n_exported = 0;

for k = 1:n_logit_sess
    tr = logit_sessArray{k};

    % Replicate the regression inline (same as computeLogitRegression_symmetricRew)
    resp = [tr.Well_id] == 'R';
    rewWell = [tr.Rewarded_well] == 'R';
    rew = resp == rewWell;

    Ypred = [1, double(~diff(resp))*2-1];
    Y = (Ypred(n_back+1:end)'+1)/2+1;

    X = [];
    for m = 1:n_back
        X(2*m-1,:) = Ypred(n_back-m+1:end-m);
        X(2*m,:) = rew(n_back-m+1:end-m).*2-1;
    end
    X = X';

    try
        [B, ~, stats] = mnrfit(X, Y);
        fitY = mnrval(B, X);
        fitY = round(fitY(:,1)) + 1;
        accuracy = sum(fitY == Y(:,1)) / numel(fitY);

        n_exported = n_exported + 1;
        T6_rat{n_exported, 1} = char(tr(1).Rat_id);
        T6_date{n_exported, 1} = char(tr(1).Date);
        T6_drug{n_exported, 1} = char(tr(1).Drug);
        T6_coeffs(n_exported, :) = B(:)';
        T6_accuracy(n_exported, 1) = accuracy;
    catch
        fprintf('  Skipping %s %s (mnrfit failed)\n', char(tr(1).Rat_id), char(tr(1).Date));
    end

    clear X Y fitY;
end

if n_exported > 0
    T6 = table(T6_rat, T6_date, T6_drug, T6_accuracy, ...
        'VariableNames', {'rat_id', 'date', 'drug', 'accuracy'});
    for ci = 1:(2*n_back + 1)
        T6.(pred_names{ci}) = T6_coeffs(:, ci);
    end

    writetable(T6, fullfile(outdir, 'logistic_regression.csv'));
    fprintf('Wrote logistic_regression.csv (%d sessions)\n', n_exported);
else
    fprintf('WARNING: No sessions had valid logistic regression results.\n');
    fprintf('This may be normal if mnrfit fails on all sessions.\n');
    fprintf('The Python test will skip gracefully.\n');
end


%% =========================================================================
%  TABLE 7: Extended derived fields — spot check
%  test_day_idx, consec_trial_idx, prob_same, prob_no_resp
%  Export per-session summary for validation
%  =========================================================================
fprintf('\n--- TABLE 7: Extended derived fields ---\n');

sessArray = parse1d(AllTR_l, 'Ses_id');
nSess = numel(sessArray);

T7_rat = cell(nSess, 1);
T7_date = cell(nSess, 1);
T7_drug = cell(nSess, 1);
T7_ntrials = nan(nSess, 1);
T7_test_day_idx = nan(nSess, 1);
T7_first_consec_trial = nan(nSess, 1);
T7_last_consec_trial = nan(nSess, 1);
T7_prob_same = nan(nSess, 1);

for k = 1:nSess
    tr = sessArray{k};
    T7_rat{k} = char(tr(1).Rat_id);
    T7_date{k} = char(tr(1).Date);
    T7_drug{k} = char(tr(1).Drug);
    T7_ntrials(k) = numel(tr);
    T7_test_day_idx(k) = tr(1).TestDay_idx;
    T7_first_consec_trial(k) = tr(1).ConsecTrialAcrossSess_indx;
    T7_last_consec_trial(k) = tr(end).ConsecTrialAcrossSess_indx;

    % Prob same: fraction of trials where animal chose same well as previous
    wells = [tr.Well_id];
    if numel(wells) > 1
        same_count = sum(wells(2:end) == wells(1:end-1));
        T7_prob_same(k) = same_count / (numel(wells) - 1);
    end
end

T7 = table(T7_rat, T7_date, T7_drug, T7_ntrials, T7_test_day_idx, ...
    T7_first_consec_trial, T7_last_consec_trial, T7_prob_same, ...
    'VariableNames', {'rat_id', 'date', 'drug', 'num_trials', ...
    'test_day_idx', 'first_consec_trial', 'last_consec_trial', 'prob_same'});
writetable(T7, fullfile(outdir, 'extended_fields.csv'));
fprintf('Wrote extended_fields.csv (%d rows)\n', nSess);


%% =========================================================================
%  TABLE 8: Cross-prediction — testOfFit
%  Fit regression on 'none', evaluate on 'clon' — export R² and RMSE
%  =========================================================================
fprintf('\n--- TABLE 8: Cross-prediction ---\n');

% We already have the baseline (none) regression from Table 5: b_base
% Now evaluate it on clon condition binned data

clonTR = TR_oneWell_loss(allDrugNom == 'clon');
[~, indx_bin] = histc([clonTR.InterTrialInterval], bins_ls);
tmp = num2cell(indx_bin);
[clonTR.Grouped_trial_indx] = tmp{:};

ds_clon = makeDS('LoseSwitch_NoMultWellResp_flg', clonTR, {'Grouped_trial_indx'});
ds_clon_ok = ds_clon(ds_clon.GroupCount > n_thresh_ls, :);

xvals_clon = bins_ls(str2num(char(ds_clon_ok.Grouped_trial_indx)) + 1);
x_clon = log10(xvals_clon ./ 1000)';
y_clon = ds_clon_ok.LoseSwitch_NoMultWellResp_flg;

valid_clon = x_clon > 0 & x_clon < x_max;
x_clon_test = x_clon(valid_clon);
y_clon_test = y_clon(valid_clon);

% Predict clon data using baseline model
y_clon_pred = b_base(1) + b_base(2) * x_clon_test;
residuals = y_clon_test - y_clon_pred;
SS_res = sum(residuals.^2);
SS_tot = sum((y_clon_test - mean(y_clon_test)).^2);
r2_cross = 1 - SS_res / SS_tot;
rmse_cross = sqrt(mean(residuals.^2));

T8 = table(x_clon_test, y_clon_test, y_clon_pred, residuals, ...
    'VariableNames', {'x', 'y_observed', 'y_predicted', 'residual'});
writetable(T8, fullfile(outdir, 'cross_prediction_ls.csv'));

T8_summary = table(r2_cross, rmse_cross, numel(x_clon_test), ...
    'VariableNames', {'r2', 'rmse', 'n_bins'});
writetable(T8_summary, fullfile(outdir, 'cross_prediction_ls_summary.csv'));
fprintf('Wrote cross_prediction_ls.csv (%d rows) and summary\n', height(T8));
fprintf('Cross-prediction R²=%.6f, RMSE=%.6f\n', r2_cross, rmse_cross);


%% =========================================================================
%  TABLE 9: ITI-binned win_stay per subject (for per-subject regression)
%  Export binned data for P3316 none condition — enables debugging
%  =========================================================================
fprintf('\n--- TABLE 9: Debug binned data for P3316 none ---\n');

debugTR = TR_oneWell_win(allDrugNomWin == 'none' & allRatNomWin == 'P3316');
if ~isempty(debugTR)
    [~, indx_bin] = histc([debugTR.InterTrialInterval], bins_ws);
    tmp = num2cell(indx_bin);
    [debugTR.Grouped_trial_indx] = tmp{:};

    ds_debug = makeDS('WinStay_NoMultWellResp_flg', debugTR, {'Grouped_trial_indx'});

    xvals_d = bins_ws(str2num(char(ds_debug.Grouped_trial_indx)) + 1);
    x_log_d = log10(xvals_d ./ 1000)';
    y_vals_d = ds_debug.WinStay_NoMultWellResp_flg;
    counts_d = ds_debug.GroupCount;

    T9 = table(xvals_d', x_log_d, y_vals_d, counts_d, ...
        'VariableNames', {'right_edge_ms', 'x_log10', 'mean', 'count'});
    writetable(T9, fullfile(outdir, 'debug_binned_ws_P3316_none.csv'));
    fprintf('Wrote debug_binned_ws_P3316_none.csv (%d rows)\n', height(T9));
end


fprintf('\n=== All new function validation files exported to %s/ ===\n', outdir);
fprintf('Now run: pytest tests/test_crossval_new.py -v\n');


%% =========================================================================
%  HELPER: Weighted polynomial fit
%  Matlab's polyfit doesn't support weights, so we implement it.
%  =========================================================================
function p = polyfit_weighted(x, y, n, w)
    % Weighted polynomial fit of degree n.
    % x, y: data vectors
    % n: polynomial degree
    % w: weight vector
    %
    % Returns p = [a_n, ..., a_1, a_0] (highest power first, like polyfit)

    x = x(:);
    y = y(:);
    w = w(:);

    % Build Vandermonde matrix
    V = zeros(numel(x), n+1);
    for j = 0:n
        V(:, n+1-j) = x.^j;
    end

    % Weighted least squares: (V'WV)^-1 V'Wy
    W = diag(w);
    p = (V' * W * V) \ (V' * W * y);
    p = p';  % row vector like polyfit
end
