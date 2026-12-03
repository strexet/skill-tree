# Build and Release

The source package is private and declares version 0.13.0. `package.json` and `.skill-tree/config/flavors.json` carry matching release versions. The composer records the source release in representative packages. An installed project profile records the release activated by the owned installer for that project. The [changelog](../../changelog.md) records release changes.

`python3 .skill-tree/scripts/sync-skill-references.py` regenerates representative packages from canonical inputs. The [testing policy](testing.md) owns local qualification boundaries. [Installation](install.md) owns project-scoped installation and local-manager commands.

There is no application bundle or hosted service in the source package. Shell wrappers dispatch to the Node installer. Source qualification uses static checks and temporary Git/project fixtures.

Version changes, commits, publication, push, tags and external PR operations require applicable explicit developer scope. Local checks supply no publication authorization. [PR review cycle](../common/references/pr-review-cycle.md) owns provider-confirmed readiness and merge evidence.

## Deliver the release to develop

For the Skill Tree source repository, synchronize the accepted release on `main` into `develop` under the repository's delivery policy. Verify that the exact release commit is present on the intended `develop` branch before qualifying the source repository's installation. An unpublished local release remains a local input until the owner authorizes publication.

Activate the full source-repository profile from the accepted release, verify the installed package set and commit the tracked installation on `develop`. Record the release commit and the separate installation commit. Preserve the live queue, derive navigation from the current queue when needed, and keep unrelated local changes outside the installation commit. Check the launch prerequisites from the branch and worktree that own the next run. [Installation closeout](install.md#deliver-and-verify-an-installation) applies to each additional receiving repository under that repository's branch policy.
