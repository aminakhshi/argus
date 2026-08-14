%% export_matlab_values.m
%
% Run this in Matlab to export numerical values for validation against Python.
% Saves CSV files to validation/matlab_output/ that the Python comparison
% script reads.
%
% Before running:
%   - cd to the project root (the `argus/` folder; was previously
%     named `mp-ai-analysis/` before the rename)
%   - Make sure the Functions folder is on your path:
%       addpath('matlab_reference/Functions')
%   - Make sure data is accessible from the current folder

%% Setup
% Paths below are relative to the project root (cd there before running).
addpath(fullfile(pwd, 'matlab_reference', 'Functions'));
path = fullfile(pwd, 'data');
outdir = 'validation/matlab_output';

if ~exist(outdir, 'dir'); mkdir(outdir); end

%% Load data (same as example_PM_clonidinePilot.m)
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
%  TABLE 1: Session-level summary
%  One row per (Rat_id, Date) = per session.
%  =========================================================================
sessArray = parse1d(AllTR_l, 'Ses_id');
nSess = numel(sessArray);

T1_rat = cell(nSess, 1);
T1_date = cell(nSess, 1);
T1_drug = cell(nSess, 1);
T1_ntrials = nan(nSess, 1);
T1_pctcorrect = nan(nSess, 1);
T1_entropy = nan(nSess, 1);
T1_probR = nan(nSess, 1);
T1_probWS = nan(nSess, 1);
T1_probLS = nan(nSess, 1);
T1_meanITI = nan(nSess, 1);
T1_meanRT = nan(nSess, 1);
T1_meanRespT = nan(nSess, 1);

for k = 1:nSess
    tr = sessArray{k};
    T1_rat{k} = char(tr(1).Rat_id);
    T1_date{k} = char(tr(1).Date);
    T1_drug{k} = char(tr(1).Drug);
    T1_ntrials(k) = tr(1).Session.NumTrials;
    T1_pctcorrect(k) = tr(1).Session.PercentCorrectChoice;
    T1_entropy(k) = tr(1).Session.RespEntropy;
    T1_probR(k) = tr(1).Session.ProbR;
    T1_probWS(k) = tr(1).Session.ProbWinStay;
    T1_probLS(k) = tr(1).Session.ProbLoseSwitch;
    iti_vals = [tr.InterTrialInterval];
    T1_meanITI(k) = nanmean(iti_vals);
    rt_vals = [tr.ReactTime];
    T1_meanRT(k) = nanmean(rt_vals);
    respt_vals = [tr.ResponseTime];
    T1_meanRespT(k) = nanmean(respt_vals);
end

T1 = table(T1_rat, T1_date, T1_drug, T1_ntrials, T1_pctcorrect, T1_entropy, ...
    T1_probR, T1_probWS, T1_probLS, T1_meanITI, T1_meanRT, T1_meanRespT, ...
    'VariableNames', {'rat_id', 'date', 'drug', 'num_trials', 'pct_correct', ...
    'entropy', 'prob_r', 'prob_win_stay', 'prob_lose_switch', 'mean_iti', ...
    'mean_react_time', 'mean_response_time'});
writetable(T1, fullfile(outdir, 'session_summary.csv'));
fprintf('Wrote session_summary.csv (%d rows)\n', nSess);

%% =========================================================================
%  TABLE 2: Trial-level spot checks
%  Export first 10 trials of P3316 2024-05-13 for detailed comparison.
%  =========================================================================
% Use nominal comparison (== works on nominals, strcmp does not)
spotTR = AllTR_l([AllTR_l.Rat_id] == 'P3316' & [AllTR_l.Date] == '2024-05-13');
nSpot = min(10, numel(spotTR));

T2_trial = nan(nSpot, 1);
T2_well = cell(nSpot, 1);
T2_error = nan(nSpot, 1);
T2_iti = nan(nSpot, 1);
T2_rt = nan(nSpot, 1);
T2_respt = nan(nSpot, 1);
T2_initt = nan(nSpot, 1);
T2_ws_all = nan(nSpot, 1);
T2_ls_all = nan(nSpot, 1);
T2_ws_nomult = nan(nSpot, 1);
T2_ls_nomult = nan(nSpot, 1);
T2_sampled_both = nan(nSpot, 1);

for k = 1:nSpot
    T2_trial(k) = spotTR(k).TrialInSession_indx;
    T2_well{k} = char(spotTR(k).Well_id);
    T2_error(k) = spotTR(k).Error_flg;
    T2_iti(k) = spotTR(k).InterTrialInterval;
    T2_rt(k) = spotTR(k).ReactTime;
    T2_respt(k) = spotTR(k).ResponseTime;
    T2_initt(k) = spotTR(k).InitTime;
    T2_ws_all(k) = spotTR(k).WinStay_all_flg;
    T2_ls_all(k) = spotTR(k).LoseSwitch_all_flg;
    T2_ws_nomult(k) = spotTR(k).WinStay_NoMultWellResp_flg;
    T2_ls_nomult(k) = spotTR(k).LoseSwitch_NoMultWellResp_flg;
    T2_sampled_both(k) = spotTR(k).SampledBothWellsBeforeTrial_flg;
end

T2 = table(T2_trial, T2_well, T2_error, T2_iti, T2_rt, T2_respt, T2_initt, ...
    T2_ws_all, T2_ls_all, T2_ws_nomult, T2_ls_nomult, T2_sampled_both, ...
    'VariableNames', {'trial_number', 'well_id', 'error_flg', 'iti', ...
    'react_time', 'response_time', 'init_time', ...
    'win_stay_all', 'lose_switch_all', 'win_stay_nomult', 'lose_switch_nomult', ...
    'sampled_both_wells'});
writetable(T2, fullfile(outdir, 'trial_spot_check.csv'));
fprintf('Wrote trial_spot_check.csv (%d rows)\n', nSpot);

%% =========================================================================
%  TABLE 3: ITI regression — lose_switch binned data
%  =========================================================================
TR_oneWell = AllTR_l([AllTR_l.SampledBothWellsBeforeTrial_flg] == 0);
TR_oneWell_loss = TR_oneWell(~isnan([TR_oneWell.LoseSwitch_NoMultWellResp_flg]));

bins_ls = [1:700:50000];
n_thresh_ls = 60;

% Process each drug condition separately
% Drug is nominal — get unique levels via getlabels or categories
allDrugNom = [TR_oneWell_loss.Drug];
drugs_loss = categories(allDrugNom);
if isempty(drugs_loss)  % fallback: try getlabels for older nominal
    drugs_loss = getlabels(allDrugNom);
end
drugs_loss = drugs_loss(~cellfun('isempty', drugs_loss)); % skip unlabelled
for di = 1:numel(drugs_loss)
    drug = drugs_loss{di};
    trDrug = TR_oneWell_loss(allDrugNom == drug);

    [nITI, indx_bin] = histc([trDrug.InterTrialInterval], bins_ls);
    tmp = num2cell(indx_bin);
    [trDrug.Grouped_trial_indx] = tmp{:};

    ds = makeDS('LoseSwitch_NoMultWellResp_flg', trDrug, {'Grouped_trial_indx'});
    ds_ok = ds(ds.GroupCount > n_thresh_ls, :);

    [numOK, ~] = size(ds_ok);
    if numOK < 1; continue; end

    xvals = bins_ls(str2num(char(ds_ok.Grouped_trial_indx)) + 1);
    x_log = log10(xvals ./ 1000)';
    y_vals = ds_ok.LoseSwitch_NoMultWellResp_flg;
    counts = ds_ok.GroupCount;

    T3 = table(xvals', x_log, y_vals, counts, ...
        'VariableNames', {'right_edge_ms', 'x_log10', 'mean', 'count'});
    writetable(T3, fullfile(outdir, ['iti_ls_binned_' drug '.csv']));
    fprintf('Wrote iti_ls_binned_%s.csv (%d bins)\n', drug, numOK);
end

%% =========================================================================
%  TABLE 4: ITI regression — win_stay binned data
%  =========================================================================
TR_oneWell_win = TR_oneWell(isnan([TR_oneWell.LoseSwitch_NoMultWellResp_flg]));

bins_ws = [1:1800:50000];
n_thresh_ws = 30;

allDrugNomWin = [TR_oneWell_win.Drug];
drugs_win = categories(allDrugNomWin);
if isempty(drugs_win)
    drugs_win = getlabels(allDrugNomWin);
end
drugs_win = drugs_win(~cellfun('isempty', drugs_win)); % skip unlabelled
for di = 1:numel(drugs_win)
    drug = drugs_win{di};
    trDrug = TR_oneWell_win(allDrugNomWin == drug);

    [nITI, indx_bin] = histc([trDrug.InterTrialInterval], bins_ws);
    tmp = num2cell(indx_bin);
    [trDrug.Grouped_trial_indx] = tmp{:};

    ds = makeDS('WinStay_NoMultWellResp_flg', trDrug, {'Grouped_trial_indx'});
    ds_ok = ds(ds.GroupCount > n_thresh_ws, :);

    [numOK, ~] = size(ds_ok);
    if numOK < 1; continue; end

    xvals = bins_ws(str2num(char(ds_ok.Grouped_trial_indx)) + 1);
    x_log = log10(xvals ./ 1000)';
    y_vals = ds_ok.WinStay_NoMultWellResp_flg;
    counts = ds_ok.GroupCount;

    T4 = table(xvals', x_log, y_vals, counts, ...
        'VariableNames', {'right_edge_ms', 'x_log10', 'mean', 'count'});
    writetable(T4, fullfile(outdir, ['iti_ws_binned_' drug '.csv']));
    fprintf('Wrote iti_ws_binned_%s.csv (%d bins)\n', drug, numOK);
end

%% =========================================================================
%  TABLE 5: Trial-binned means (lose_switch by Drug × trial bin)
%  Matlab: makeDS('LoseSwitch_NoMultWellResp_flg', f100,
%          {'Drug','Grouped_trial_indx','Rat_id'}, {'Ses_id'})
%  =========================================================================
f100 = AllTR_l([AllTR_l.TrialInSession_indx] < 180);
tmp = num2cell(floor(([f100.TrialInSession_indx]-1) ./ 20) + 1);
[f100.Grouped_trial_indx] = tmp{:};

groups = {'Drug', 'Grouped_trial_indx', 'Rat_id'};
avgLevel = {'Ses_id'};
ds_tb = makeDS('LoseSwitch_NoMultWellResp_flg', f100, groups, avgLevel);

% Extract final averaged dataset (Drug × trial_bin level)
drug_vals = cellstr(char(ds_tb.Drug));
bin_vals = str2num(char(ds_tb.Grouped_trial_indx));
mean_vals = ds_tb.LoseSwitch_NoMultWellResp_flg;
count_vals = ds_tb.GroupCount;

T5 = table(drug_vals, bin_vals, mean_vals, count_vals, ...
    'VariableNames', {'drug', 'trial_bin', 'mean', 'count'});
writetable(T5, fullfile(outdir, 'trial_binned_ls.csv'));
fprintf('Wrote trial_binned_ls.csv (%d rows)\n', height(T5));

%% =========================================================================
%  TABLE 6: Trial-binned means for MULTIPLE variables
%  Same grouping: makeDS(var, f100, {'Drug','Grouped_trial_indx','Rat_id'}, {'Ses_id'})
%  This validates compute_trial_bin_means for each metric.
%  =========================================================================
trialbin_vars = {'ResponseTime', 'WinStay_NoMultWellResp_flg', ...
    'SampledBothWellsBeforeTrial_flg', 'InterTrialInterval'};
trialbin_fnames = {'response_time', 'win_stay', 'sampled_both_wells', 'iti'};

for vi = 1:numel(trialbin_vars)
    varName = trialbin_vars{vi};
    fname = trialbin_fnames{vi};
    ds_v = makeDS(varName, f100, groups, avgLevel);
    drug_v = cellstr(char(ds_v.Drug));
    bin_v = str2num(char(ds_v.Grouped_trial_indx));
    mean_v = ds_v.(varName);
    count_v = ds_v.GroupCount;
    T6 = table(drug_v, bin_v, mean_v, count_v, ...
        'VariableNames', {'drug', 'trial_bin', 'mean', 'count'});
    outfile = ['trial_binned_' fname '.csv'];
    writetable(T6, fullfile(outdir, outfile));
    fprintf('Wrote %s (%d rows)\n', outfile, height(T6));
end

%% =========================================================================
%  TABLE 7: Time-binned means grouped by DRUG (not Group_id)
%  NOTE: The original example_PM_clonidinePilot.m uses Group_id for
%  time-binned plots (line 179), but Group_id is never set in that script.
%  We use Drug here, which is the correct grouping for this experiment.
%  =========================================================================
TR_rate = AllTR_l([AllTR_l.SessionTime]./60 > 0 & [AllTR_l.SessionTime]./60 < 45);
binsInTime = 300;
tmp = num2cell(floor(([TR_rate.SessionTime]-1)./(binsInTime))+1);
[TR_rate.Grouped_trial_indx] = tmp{:};

timebin_vars = {'InterTrialInterval', 'ResponseTime', ...
    'SampledBothWellsBeforeTrial_flg', 'WinStay_NoMultWellResp_flg'};
timebin_fnames = {'iti', 'response_time', 'sampled_both_wells', 'win_stay'};

groups_time = {'Drug', 'Grouped_trial_indx', 'Rat_id'};
for vi = 1:numel(timebin_vars)
    varName = timebin_vars{vi};
    fname = timebin_fnames{vi};
    ds_v = makeDS(varName, TR_rate, groups_time, {'Ses_id'});
    drug_v = cellstr(char(ds_v.Drug));
    bin_v = str2num(char(ds_v.Grouped_trial_indx));
    mean_v = ds_v.(varName);
    count_v = ds_v.GroupCount;
    T7 = table(drug_v, bin_v, mean_v, count_v, ...
        'VariableNames', {'drug', 'time_bin', 'mean', 'count'});
    outfile = ['time_binned_' fname '.csv'];
    writetable(T7, fullfile(outdir, outfile));
    fprintf('Wrote %s (%d rows)\n', outfile, height(T7));
end

%% =========================================================================
%  TABLE 8: Session-level lick counts
%  Mean LicksBeforeRew and LicksTotal per session.
%  =========================================================================
T8_rat = cell(nSess, 1);
T8_date = cell(nSess, 1);
T8_drug = cell(nSess, 1);
T8_licksBefore = nan(nSess, 1);
T8_licksTotal = nan(nSess, 1);

for k = 1:nSess
    tr = sessArray{k};
    T8_rat{k} = char(tr(1).Rat_id);
    T8_date{k} = char(tr(1).Date);
    T8_drug{k} = char(tr(1).Drug);
    T8_licksBefore(k) = nanmean([tr.LicksBeforeRew]);
    T8_licksTotal(k) = nanmean([tr.LicksTotal]);
end

T8 = table(T8_rat, T8_date, T8_drug, T8_licksBefore, T8_licksTotal, ...
    'VariableNames', {'rat_id', 'date', 'drug', 'mean_licks_before_rew', ...
    'mean_licks_total'});
writetable(T8, fullfile(outdir, 'session_lick_counts.csv'));
fprintf('Wrote session_lick_counts.csv (%d rows)\n', nSess);

fprintf('\n=== All validation files exported to %s/ ===\n', outdir);
