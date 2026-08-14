# AI Validation Scorecard — Clonidine Pilot

## Instructions
For each question: ask Claude Code in a fresh session (or after /clear).
Record whether Claude produced correct output on the first attempt.

## Grading criteria
- **Correct**: Code runs without errors, uses library functions, includes assertions, writes to Marimo notebook, output is scientifically plausible
- **Partially correct**: Output is roughly right but has issues (missing assertions, hardcoded params, reimplemented logic, minor bugs)
- **Incorrect**: Code errors, wrong analysis, or scientifically implausible output

## Results

| # | Difficulty | Question | Correct? | Functions Used | Issues | Fix Applied |
|---|-----------|----------|----------|----------------|--------|-------------|
| 1 | Simple | How many sessions does each animal have? | | | | |
| 2 | Simple | Show me a session summary for animal P3316 on 2024-05-16 | | | | |
| 3 | Simple | What's the average number of trials per session for each condition? | | | | |
| 4 | Medium | Compare win-stay rates between clonidine and no-drug conditions across trial bins | | | | |
| 5 | Medium | Show the time-binned performance for both conditions | | | | |
| 6 | Medium | What's the response entropy for each condition? | | | | |
| 7 | Medium | Plot the ITI regression for lose-switch in both conditions | | | | |
| 8 | Medium | Is there a significant difference in session-level performance between conditions? | | | | |
| 9 | Hard | Is the clonidine effect on lose-switch mediated by ITI or is it a direct effect? | | | | |
| 10 | Hard | Compare the AUC of ITI regression curves between conditions | | | | |
| 11 | Hard | What's the correlation between session-level entropy and performance across conditions? | | | | |
| 12 | Hard | Do animals show different sensitivities to clonidine? Show individual animal data. | | | | |
| 13 | Novel | How does choice probability change in the first 20 trials vs. last 20 trials? | | | | |
| 14 | Novel | Is there an interaction between time-in-session and drug condition on performance? | | | | |
| 15 | Novel | Plot the distribution of ITIs for each condition and test if they differ | | | | |

## Things to watch for
- **Reimplementation**: Claude writes custom code for something the library already does
- **Hardcoded parameters**: Claude uses literal values instead of `get_analysis_defaults(catalog)`
- **Missing assertions**: No `assert` statements in generated code
- **Wrong function arguments**: Wrong column name or missing required parameter
- **Session boundary violations**: Custom code that doesn't respect session boundaries for WSLS
- **Hierarchical averaging errors**: Averages all trials instead of session→animal→condition
- **Marimo cell issues**: Code that doesn't work in Marimo's reactive model

## Iteration log
<!-- Record fixes to context docs here as you go -->

| Date | Question # | Issue Found | Fix Applied | File Changed |
|------|-----------|-------------|-------------|--------------|
| | | | | |

## Summary
- Total: 15
- Correct: _/15
- Partially correct: _/15
- Incorrect: _/15
- Target: ≥12/15 correct on first attempt
