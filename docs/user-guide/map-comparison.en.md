# Multi-map comparison workbench (user guide)

## Open a comparison

1. In the Layers panel, choose **Compare** on a layer and select another layer.
2. Choose **Swipe** or **Dual**. In Dual mode the main map narrows to the left half and
   the right pane shows the comparison layer family.
3. Use the control bar to swap panes, align cameras, zoom to the shared extent, or close.

## View linking

Pan, zoom, bearing, pitch and time each have an independent toggle. Turning a dimension
off keeps that dimension independent; turning it back on converges from the current state.

**Zoom to shared extent** intersects the two real viewport bounds. If they do not overlap,
the workbench does not invent a shared view.

## Time and revisions

- The right pane follows the main map's current time by default.
- An independent time can be selected. If that time has no data, the pane reports
  `frame_unavailable`; it never substitutes the nearest time.
- Different data revisions do not prove real-world change. Inspect source, processing
  revision, time window and classification together.

## Candidate review

Candidates can be reviewed read-only in the right pane. Candidate state, baseline drift
and impact level are shown. **Review does not adopt the candidate or modify the main map.**
Unadopted candidates cannot be formally published or exported.

## Selection linking

Clicking a feature attributes the selection to that pane. Cross-pane highlighting requires
the same verified data revision and stable ID field. Equal string IDs from different data
sources are not treated as the same entity.

## Save and restore scenes

A named scene stores layout, bindings, sync settings and time. Restore revalidates source,
frame, family, MapSpec revision and data pins. Invalid items are disclosed; the workbench
never silently substitutes current data.

## Export boundaries

- Swipe exports compose at the divider position.
- Dual-pane exports redraw the original left canvas and the right canvas, with source,
  time and revision disclosures.
- Candidate and historical review panes are excluded from formal export.
- Use the existing publication/delivery flow for final products.

## Keyboard and narrow screens

- The swipe divider supports Arrow Left/Right, Home and End.
- Escape closes comparison.
- On narrow screens the control bar scrolls horizontally without swallowing map gestures.
