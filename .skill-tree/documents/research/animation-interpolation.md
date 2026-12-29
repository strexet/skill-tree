# Dense animation at a fixed duration

## Inputs and comparison

Loop r1 uses six original premultiplied RGBA drawings at multiples of 1/6 second on a 64 by 48 canvas. The ordered byte digest is `0363fa88ce54881f84be8e31af892dd809d17799e3a60708209b0c14beb86fdb`. Run `python3 -B .skill-tree/tests/test-animation-interpolation.py` for the raw replay and public timeline tests. The original drawing code and Python 3.15 standard library under the PSF license need no third party weights, provider, media or separate license purchase.

Each row starts with the same six drawings. The output count equals FPS for exactly one second. The last exposure precedes the wrap. Draw rasterizes every missing pose from the original motion law. Hold repeats the preceding drawing. Blend linearly interpolates premultiplied channels between neighboring keys including the wrap. Repair rasterizes the four moving intervals and blends the two rests. Fresh counts additional rendered drawings and mixed counts interpolated frames. Count the remaining exposures after six keys as repeats. No arm generates model images. All rows used zero retries, zero provider calls and zero credits. Local compute has no measured monetary rate.

## Raw counts

| FPS | Arm | Fresh | Mixed | Badge | Ghost | Alpha | Ink | Foot | Seam | Shift px | Unknown | ns |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12 | draw | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 192250 |
| 12 | hold | 0 | 0 | 4 | 0 | 4 | 4 | 2 | 1 | 11.97 | 0 | 41708 |
| 12 | blend | 0 | 6 | 4 | 4 | 4 | 4 | 0 | 1 | 5.5 | 0 | 2044417 |
| 12 | repair | 4 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 427042 |
| 24 | draw | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 551125 |
| 24 | hold | 0 | 0 | 12 | 0 | 12 | 12 | 6 | 1 | 15.44 | 0 | 119167 |
| 24 | blend | 0 | 18 | 10 | 12 | 12 | 12 | 0 | 1 | 7.82 | 0 | 7038833 |
| 24 | repair | 12 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 1125625 |
| 30 | draw | 24 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 867625 |
| 30 | hold | 0 | 0 | 16 | 0 | 16 | 16 | 8 | 1 | 16.44 | 0 | 175209 |
| 30 | blend | 0 | 24 | 14 | 16 | 16 | 16 | 0 | 1 | 8.3 | 0 | 7053750 |
| 30 | repair | 16 | 8 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 1445417 |
| 60 | draw | 54 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 1644083 |
| 60 | hold | 0 | 0 | 36 | 0 | 36 | 36 | 18 | 1 | 18.44 | 0 | 352916 |
| 60 | blend | 0 | 54 | 30 | 36 | 36 | 36 | 0 | 1 | 11.01 | 0 | 15129334 |
| 60 | repair | 36 | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0 | 3430834 |

Badge counts frames with a missing, displaced or extra solid red identity mark against the visible reference mask. Occlusion can hide the mark in both frames. Badge mismatch alone cannot establish a semantic identity swap. Ghost counts frames with extra fractional coverage of at least 24/255 outside the expected shape excluding the designed half alpha rim. Alpha and ink count frames with any opacity or solid outline mask mismatch. Foot compares solid sole contact on row 43. Faded feet can pass the contact check while failing ghost and ink. Seam counts an incorrect final pose before the exact first key out of one join. Shift gives peak absolute horizontal offset of the visible turquoise mask centroid. Unknown counts frames without a comparable centroid. The pole biases centroids during occlusion.

All 16 schedules have zero presentation drift on the rational frame grid. Maximum age of a held pose in milliseconds at 12, 24, 30 and 60 FPS was 83.33, 125, 133.33 and 150. The other arms sample the requested time with zero timestamp lag. At 30 FPS the turn at 1/4 second falls between samples. No encoded clock was measured. Elapsed nanoseconds cover one local arm64 synthesis pass per row excluding setup, scoring and display. The Python blend loop cost more than drawing the simple shapes. No throughput ranking transfers to production rendering.

## Visible review and decision

Inspection of all four rates included the first rest, takeoff, turn, pole crossing, approach to landing, return and final exposure. Draw keeps the antenna and rim sharp. Hold sticks to the floor then disappears behind the pole too long. Blend leaves a faded upright figure on the floor during flight and splits contours near the pole. Higher rates retain the defect. Repair matches the reference in every sampled pixel by construction. The reference uses the same analytic renderer and provides no independent evidence of artistic quality.

Only intervals [0, 1/6) and [1/2, 2/3) have unchanged poses throughout. Holds and blends matched there. Every moving interval failed on interior samples, including the wrap. Use fresh drawings and review the visible side, landing and join on changes to motion or occlusion. Preserve the interpolated origin and seek a new decision for changed accepted images. Do not infer approval from a matching endpoint.

No implementation change follows from a deliberately naive crossfade. The active drawing route already distinguishes holds, direct generation and imported interpolated origins. No defect in the tested timing path surfaced and no new task is justified. Optical flow, learned interpolation, provider price, retries on real artwork and independent owner preference remain unmeasured.
