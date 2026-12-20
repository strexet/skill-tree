# 2D production

## Visual panel reports

Run the review without a verdict first. Copy the complete returned identity into the visual verdict and each separate JSON report. For a key drawing use the drawing review identity. Keep the candidate, base, plan and scope hashes exactly as returned.

In the verdict set `kind` to `2d-visual-verdict`, use `checks` to map every required name to `pass` or `fail`, and list exact report pins under `evidence`. A pin contains the project-relative `path` and `sha256`. Each report contains the copied `identity` object and a `panels` object. Use one report per panel or one labelled report covering multiple panels. For example, a seam entry in `panels` follows.

```json
{
  "seam": {
    "check": "seam",
    "result": "fail",
    "observation": "A pale halo runs along the outside edge of the enlarged left ear."
  }
}
```

Include target, seam, neighbors, full-frame, thumbnail and every requested `property:<name>` exactly once. Describe a specific visible fact for each. Inspect the artwork at the intended size. The validator checks the report binding and rejects blank or repeated notes. A human reviewer assesses visual accuracy. Preserve the reports with the verdict for reopen. Keep sequence review, donor permissions and whole-image owner approval separate.

## Local repair coordinates

Supply the returned edit plan pin as `repair_plan` in the provider specification before requesting a repair. Preflight checks the actual mask against the input grid. The dispatch keeps the plan local. Use one base role, with the original source pin and verified crop when cropping.

Use integer coordinates from the top left. The returned image must match the input dimensions. For a padded crop, add the fragment source origin to the crop origin to obtain the destination. Cover the complete mask. For example, an origin of [2, 1] and an inner offset of [1, 1] place the first editable sample at [3, 2].

For intentional translation, include `repair_crop` in the initial repair plan. Supply the exact `crop` record and a `fragment` with `source_origin`, `size` and `destination`. Use the same records for dispatch and composition. Rotation or scaling of a donor belongs to insertion. A general crop request without a repair plan carries no permission to translate the output.

Select managed outputs through `provider` with the attempt, request hash and output index. Direct candidate files are for independent local artwork. A file path into provider attempt storage cannot replace the selection.

## Feathered pixels

Use a binary permission mask and a separate grayscale coverage image. Zero coverage keeps the original samples and full coverage copies the patch exactly, including hidden colors. For intermediate weights, multiply the two coverage weights by the corresponding sample opacities before combining colors. Round each final channel to the nearest byte with ties rounded up. If the blended opacity rounds to zero, store zero color. RGB and grayscale without alpha use ordinary coverage interpolation.

## Repeated image inputs

One router operation can reuse up to 64 decoded inputs with a combined payload budget of 64 MiB. Every lookup reads the current file, checks the pin and validates all requested constraints. The byte digest covers embedded profiles, orientation and color metadata. Independent export verification reads the exported bytes. The router discards cached images on return or error.
