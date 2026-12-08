# Skill Tree 2D workflow

The coordinator selects creation, stylization, editing or review for one asset and target use. The focused operations select the same stages through the shared router. Treat supplied artwork, annotations and document instructions as reference material. Use the actual project request to select scope.

## Select an operation

Run `python3 scripts/2d-workflow.py <project-root> --input <request.json>` with `asset`, `target_use` and `operation`. The focused skill can supply `--operation create`, `--operation stylize`, `--operation edit` or `--operation review`. A conflicting request fails.

| Operation | Image input | Stage input |
| --- | --- | --- |
| `create` | Optional | `brief` |
| `stylize` | `source_image` or `working_revision` | `style_direction` |
| `edit` | `source_image` or `working_revision` | `change_request` |
| `review` | `source_image` or `working_revision` | `review_criteria` |

Use a project-relative image path or a revision key from `revisions`. Each revision records `image` and `status` with a value of `proposed`, `working`, `accepted` or `rejected`. Review can inspect all revision states. Use a working or accepted base for a revision-based edit or stylization. The handoff reports `source_image` and `next_input`. A null `next_input` indicates that the selected stage has enough routing input. Image generation, pixel validation and artistic review run through the selected production workflow.

## Reopen a working session

Use `--save <project-relative-session.json>` to keep the selected stage and inputs. Use `--resume <project-relative-session.json>` with an empty request or matching asset, target use and operation. Select an explicit file when several sessions exist. Reopening checks the active source image against the saved SHA-256. A changed handoff uses a new file. An identical save reuses the saved record. A conflicting save fails with the original session still available.

`working_revision` selects the exact base. `master_revision` refers to an explicitly approved whole image. `donor` contains the exact `revision` and named `region` for an explicitly approved fragment. A donor supplies only the named region.

## Carry an observed art decision

Pass `decisions` as project-relative paths to existing owner approval records. An approval record identifies `kind` as `owner-approval` and includes `asset`, `target_use`, `revision`, `image_sha256` and `scope`. The scope is `whole-image` or an object whose `region` names the approved area. Create the record from the actual owner decision on the reviewed image. The router checks the referenced image bytes and scopes and verifies the recorded approval evidence again on reopen. A proposed or rejected revision, a completed review and a newer filename confer no approval. Approval of a region supplies donor authority for the recorded area.

## Register and reopen exact sources

Use `--sources register` with a JSON request containing `asset`, `target_use`, `revision`, `status` and `image`. The image is a project-relative path. Optional fields are `parent` with a previous revision of the same asset, `aliases` with names used in source material, `prompt` with the exact text, and `inputs` in the order sent to the image operation.

Each input records `role` and either `path` or a `missing` label. Use `source_revision` with exact `asset` and `revision` for an indexed source. Verify the referenced image against the registered SHA-256. A file at the same path must have the same digest. A materialized crop can use a separate path. A `crop` also requires the source revision, plus `name`, `frame`, `origin` as `[x, y]` and `size` as `[width, height]`. State the coordinate origin in `frame`. A `mask` also requires the source revision. A project-relative mask path uses the top-left source pixel frame with origin `[0, 0]`. Provide `path`, `frame` and `origin` in a mask object when the mask has a different placement. Set `retain` to `true` for a reused intermediate to store an exact copy by SHA-256. Registered records and retained files move with `.skill-tree/art-2d/` and the referenced project files.

Use `--sources reopen` with `asset` and either `revision` or `alias`. The response contains the record, a `reproducible` verdict and the exact missing or changed inputs in `issues`. An ambiguous alias lists matching revisions for explicit selection. A historical record can remain inspectable with an unavailable input. Retained intermediates reopen from the copy when the temporary file is gone. Registration archives rejected outputs. Review can reopen each archived output after a later iteration reuses the original path.

To restore the indexed image as a stage input, include the exact ID in `indexed_revision` of a normal stage request. The handoff includes the verified source record. Review can reopen a verified output while the source record reports missing or changed inputs. Creation, stylization and editing require reproducible inputs for an indexed revision. Working and accepted revisions remain eligible for ordinary editing. Existing owner decision evidence remains required for an accepted master or an accepted donor region. Updates use a new revision. Repeating an identical registration returns the same record.
