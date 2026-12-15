# Component Discovery and Rendered Review

The historical Web workflow pilot tested whether a source-linked component index helped with selection and whether a second pass over the rendered interface improved the result. The ordinary workflow and browser review controls are recorded in the [Web UX qualification](../../history/validation/web-ux-workflow/acceptance.md).

## Two small synthetic routes

Two independent sessions built the same equipment request form and maintenance worklist from an identical fixture. Both could discover the same five helpers. One session also received a component index and a short review reference. The recorded total starts at the first command and ends after self-review. One failed command before the indexed session read the project was excluded.

| Measure | Ordinary workflow | Index and review reference |
| --- | ---: | ---: |
| Selection time | 12.374 s | 14.113 s |
| Existing helpers reused | 5 of 5 | 5 of 5 |
| Self-review time | 102.069 s | 75.016 s |
| Total time | 199.293 s | 207.015 s |
| Frozen Chrome 157 checks passed | 11 of 12 | 12 of 12 |
| Frozen WebKit checks passed | 10 of 12 | 10 of 12 |

Both sessions reused all available helpers. The indexed session spent 27.053 seconds less on self-review and 7.722 seconds more overall. One observation per condition cannot estimate typical savings.

## Existing application route

Two authors worked on the same signed-out reading route. One received a short index that located the shared appearance control and linked a verified example for the signed-out mode. Both authors selected the correct existing controls. A different reviewer inspected each frozen draft in a separate second pass.

| Measure | Ordinary draft | Draft with index |
| --- | ---: | ---: |
| Selection time | 133.380 s | 112.315 s |
| Draft time including selection | 245.879 s | 197.638 s |
| Additional rendered review time | 402.085 s | 372.330 s |

The indexed draft reached a valid selection 21.065 seconds earlier in the observed pair. On a 360 × 900 viewport with 32 px root text, the rendered reviews increased reading space by 299.0 px and 366.5 px, respectively. After each section jump, the reviewers measured the distance from the start of the target paragraph to the bottom of the viewport. The final versions passed the checked navigation and persistence assertions.

The two conditions used different authors and reviewers. The trial had one author per index condition, one reviewer per draft and no equally timed second pass without the review instructions. The timings exclude index preparation and automated qualification. The trials establish observed behavior for the selected routes and configurations. Wider productivity and participant outcomes remain unmeasured.

## Applying the findings

Use a short source-linked index when several consumers configure the same component differently. Confirm the selected behavior at a working call site. For navigation and responsive reading tasks, review what appears before and after the action at the supported narrow width and enlarged text. Check focus, painted visibility and usable room for the destination content. The [published replay](../../history/validation/web-ux-workflow/review-replay.json) records the negative controls for visibility and contrast.
