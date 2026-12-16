# Color Ramp & Classification Editor (User Guide)

The ramp & classification editor (ADR-0346) is a cartography workbench panel for visually editing **classification method, class breaks and the color ramp**: a live ramp bar, server-side validation, real-time preview, and saving a "ramp + classification + breaks" set as a reusable **map style template**.

## Opening

1. Ask Pi to create a thematic layer (graduated / continuous / diverging / categorical legend);
2. Context panel → Layers → the layer's "Edit style" → **Thematic authoring**;
3. Click "Ramp editor…" to open the dialog.

## Editing classification

- **Method**: quantiles / equal interval / natural breaks / standard deviation / manual.
- **Classes**: 2–16 (breaks = classes + 1; when writing back to shared cross-frame classification the server still enforces the k≤9 scientific contract separately).
- **Recompute from data**: reclassify using the current layer's field values (requires the panel to have loaded the field distribution). Natural breaks / std-dev may yield fewer classes after dedup — the panel discloses this honestly instead of padding.
- **Nudging breaks**: one input per break; `↑` / `↓` or step buttons move by ~1% of the neighbor gap and never cross adjacent breaks (strictly ascending by construction, re-validated server-side).
- **Empty-class disclosure**: classes with no data are listed honestly (never hidden or silently merged).

## Editing the ramp

- **Built-in ramps**: 18 named ramps grouped into sequential / diverging / qualitative / perceptually uniform, with colorblind-safe badges;
- **Custom ramp**: enter `#rrggbb` colors one by one; the count must equal the class count and invalid formats are flagged per entry;
- **Distinguishability warning**: when adjacent classes are too close (ΔE00 < 10) a warning is shown — **non-blocking**, but prefer colorblind-safe families (Viridis / RdBu / PuOr) for publication.

## Validation and write-back

- The editor consults server-side validation throughout (the server is the source of truth): "Apply" is disabled while invalid, with errors itemized;
- "Apply write-back" updates the **cartography panel draft** (not yet committed) — return to the thematic authoring panel and press Preview / Apply to commit through the single-transaction chain (CAS + undo) onto the MapSpec;
- Closing the editor never leaves a half-committed state: unapplied drafts are dropped with the panel.

## Templates

- "Save as template" stores the current "ramp + method + breaks" as your map style template (scoped: your own creations or same owner token);
- "Use this template" in the list loads it back into the editor;
- Templates pass the same validation at save time (no half-invalid templates).

## Preview

- The ramp swatch preview is always local (native SVG, zero dependencies);
- Compiled preview with a candidate MapSpec uses the existing render chain (zero mutation — never writes session storage); a missing rasterizer or unbound numeric raster layers disclose "preview compile unavailable" honestly.

## Keyboard

`Tab` between breaks; `↑` `↓` to nudge; every button is tabbable and Enter-activatable.

---

### Terms

| Term | Meaning |
|---|---|
| Classification method | Algorithm that splits continuous values into k classes |
| Breaks | Class boundaries, strictly ascending, count = classes + 1 |
| Color ramp (palette) | The class color sequence; MapSpec stores the catalog name |
| Ramp template | A reusable ramp + method + breaks set |
