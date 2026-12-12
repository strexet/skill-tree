# Build and Release

The source package is private and declares version 0.16.3. `package.json` and `.skill-tree/config/flavors.json` carry matching release versions. The composer records the source release in representative packages. An installed project profile records the release activated by the owned installer for that project. The [changelog](../../changelog.md) records release changes.

`python3 .skill-tree/scripts/sync-skill-references.py` regenerates representative packages from canonical inputs. The [testing policy](testing.md) owns local qualification boundaries. [Installation](install.md) owns project-scoped installation and local-manager commands.

There is no application bundle or hosted service in the source package. Shell wrappers dispatch to the Node installer. Source qualification uses static checks and temporary Git/project fixtures.

Version changes, commits, publication, push, tags and external PR operations require applicable explicit developer scope. Local checks supply no publication authorization. [PR review cycle](../common/references/pr-review-cycle.md) owns provider-confirmed readiness and merge evidence.

## Deliver the release to develop

For the Skill Tree source repository, synchronize the accepted release on `main` into `develop` under the repository's delivery policy. Verify that the exact release commit is present on the intended `develop` branch before qualifying the source repository's installation. An unpublished local release remains a local input until the owner authorizes publication.

Activate the full source-repository profile from the accepted release, verify the installed package set and commit the tracked installation on `develop`. The tracked `.skill-tree/installation/profile.json` records the `project_root` of the checkout that ran the previous installation. In a new standalone checkout of `develop`, run `node .skill-tree/installation/manager.js --rebind` before activating the release. The installer otherwise stops with a foreign ownership receipt error that names the recorded root. The rebound `project_root` is part of the installation commit. Record the release commit and the separate installation commit. Preserve the live queue, derive navigation from the current queue when needed, and keep unrelated local changes outside the installation commit. Check the launch prerequisites from the branch and worktree that own the next run. [Installation closeout](install.md#deliver-and-verify-an-installation) applies to each additional receiving repository under that repository's branch policy.

## Publish the installation package

Build the release archive from the exact published `refs/heads/main` of `https://github.com/strexet/skill-tree.git`. Run the bootstrap from the release source. Store the JSON receipt and compare two independent builds byte for byte. Extract a build in an empty directory and qualify the previous supported Director, registered Core, interrupted update and rollback using disposable installations. The supported migration floor is 0.13.0; `.skill-tree/scripts/validate-skill-repository.py` pins the floor, and raising the floor requires an explicit validator change. Every `changelog.md` version from the floor up to but excluding the current release needs an entry in the `routes` of `.skill-tree/config/release-migrations.json`. Each route key must be a changelog version below the current release, and the current release must be the top changelog heading. Run `npm run validate` before the release build; strict repository validation enforces the route rule. Record the approved source OID, tested archive SHA-256, bootstrap SHA-256, release version and supported migrations.

```sh
python3 -B .skill-tree/common/scripts/director-release-package.py discover
python3 -B .skill-tree/common/scripts/director-release-package.py build --revision "$main_oid" --output "$package"
```

Publish the archive, standalone `director-release-package.py` and checksum receipt with the versioned release pointing to that exact main commit. Verify the downloadable bytes against the approved digests. A later main revision requires a new online selection. A stored receipt and archive allow offline recovery of the approved version. The [installation protocol](install.md#update-from-a-verified-main-release) includes the old-Director bootstrap and per-recipient verification.
