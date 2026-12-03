# Decisions

- **D1**: Reuse `method_experiment` as the authoritative comparison/adoption flow. Prediction is a subsequent explicit product operation, not a second evaluator.
- **D2**: Reuse existing CV implementation. Any independent spatial holdout is an evaluation protocol adapter over the same folds/metrics, not a new splitter subsystem.
- **D3**: Prediction plans bind source ref + content revision, field, actual parameters, validation protocol digest, grid contract, budget and method/tool fingerprint.
- **D4**: Publish raster/diagnostic artifacts only after complete materialization and read-back verification. No fake ready state.
- **D5**: Variance is method-specific. Non-probabilistic methods report uncertainty as unavailable and may expose clearly labeled residual/distance/extrapolation diagnostics.
- **D6**: Agent and UI call the same domain service; LLM receives bounded summaries and refs only.
- **D7**: No vendor/Pi, attribute-table, print-template or batch-scheduler changes.
