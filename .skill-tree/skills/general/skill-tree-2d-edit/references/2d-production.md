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
