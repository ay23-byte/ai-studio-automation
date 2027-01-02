# Isolated Short render · REPAIRED, AWAITING PRODUCTION RUN

Both attempts in [Unified Studio run 53202088535](https://github.com/ay23-byte/ai-studio-automation/actions/runs/53202088535) reached visual acquisition after narration and hit the same 840-second wall limit. The diagnostic files do not identify an individual slow provider.

The 46-word, three-scene request now has a 1,575-second default. Each scene reserves time for one search including its grace period and one transfer in addition to rendering. The automatic estimate stops at 50 minutes to leave ten minutes for setup and artifact verification in the hour-long job. Explicit operator limits and process-group termination are unchanged.

Two budget assertions failed before the patch. All 15 budget and protected-manifest tests passed afterward. Require an actual reviewed MP4 before closing the production issue.
