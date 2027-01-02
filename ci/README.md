# Nix CI

GitHub Actions uses [Hestia](https://github.com/Mic92/hestia) to evaluate
`ciJobs` once and build uncached outputs in a matrix. Already-cached outputs
are omitted from the build matrix on every run. The output contains:

- `packages` and `checks` on the flake's declared systems: `x86_64-linux`,
  `aarch64-linux`, and `aarch64-darwin`. Package availability is already
  filtered by the flake's package loader.
- Home Manager activation packages, NixOS system toplevels, and nix-darwin
  systems on each configuration's own system, when it is in that list.
  Embedded Home Manager configurations are built as part of their system.

The runners are `ubuntu-24.04`, `ubuntu-24.04-arm`, and `macos-15`, respectively.
Build jobs fetch derivations from Hestia and build by store path, without
checking out or evaluating the flake again. `Nix CI result` is the stable status
check for branch protection; it also handles a fully cached, empty matrix.
GitHub reports an overall workflow result, but required status checks select
individual checks. The aggregate avoids requiring a changing set of matrix
jobs. It runs even after failures and requires evaluation and all selected
builds/checks to succeed, accepting a skipped platform only when its matrix is empty. It also
waits for the cached-output upload job when private-cache uploads are enabled.
The evaluated matrix is split by platform. Three explicit caller jobs make
`x86_64-linux`, `aarch64-linux`, and `aarch64-darwin` separate top-level graph
nodes. A platform with no uncached jobs is skipped. Each platform calls
`build-platform.yml` with three matrices: packages needed by configurations,
independent packages/checks, and configurations. The three phases share one
install/cache/build/upload step list through the `build-steps` YAML anchor;
each job declares its own matrix and dependency rules.
For `aarch64-darwin`, `ci/matrix.py` merges each phase into one job, so a run
needs at most three macOS runners (more only if jobs set their own runner labels).
See [macOS runner shortages](#macos-runner-shortages). Linux keeps one job per output.
The eval job assembles a single `build-config` JSON object containing the
Nix settings, upstream filter keys, and upload policy, then passes it
to the reusable workflow. `NIX_CONFIG` is defined once in `ci.yml`.

Actions use exact release tags in the workflows; their commit SHAs and
transitive action dependencies are pinned in
[actions.lock](../.github/workflows/actions.lock). Dependabot checks for updates
weekly and updates the workflow references and lockfile together.
Dependabot also checks the root `flake.lock` weekly for newer input commits.
It does not update pinned tags or branches declared in `flake.nix`.

Install GitHub's lockfile generator once with an authenticated GitHub CLI:

```sh
gh extension install github/gh-actions-lock --pin v0.4.1
```

After adding or changing workflows or action references, regenerate and verify
from the repository root:

```sh
gh actions-lock
gh actions-lock --verify
```

Commit the workflow changes and generated lockfile together. Do not edit the
lockfile by hand. The `Verify action lockfile` workflow checks every workflow on
pull requests and pushes to `master`; add its check to branch protection to
require verification before merging. See GitHub's
[workflow dependency lockfile documentation](https://docs.github.com/en/actions/concepts/security/workflow-dependency-lockfiles).

Hestia's binary is pinned separately with its native `version` input; keep
that release consistent across evaluation, builds, backfill, and GC when updating it.

## Triggers

Pushes to temporary branches and PR updates both trigger CI. Branch pushes
under `dependabot/**` are excluded: Dependabot's PR events provide their CI
coverage. Pushes to `deploy` remain excluded. A manually opened PR from another
branch can still produce both push and PR runs; we accept that occasional
cost to keep the workflow simple and test the PR's merge result.

## Time limits

Result aggregation and promotion each have five minutes. Evaluation and cache GC have 30 minutes. Each package/configuration
build phase and the cached-output backfill have two hours.

## macOS runner shortages

GitHub's hosted arm64 macOS pool is short of machines. Jobs which wait too long
for a runner are cancelled with "The job was not acquired by Runner of type
hosted even after multiple attempts". `timeout-minutes` does not affect this.

Combining Darwin jobs reduces how many runners we need. Builds use
`--keep-going`, so one failing output does not stop the others in its job; the
log lists every failed derivation. Hestia still caches each successful output.

If a job is cancelled this way anyway, `retry-unassigned.yml` reruns Nix CI, up
to eight attempts in total. It leaves ordinary failures, manual cancellations,
and runs superseded by a newer one alone. It reruns the whole workflow because
evaluation omits cached outputs, leaving only the missing ones to build. Like
every `workflow_run` workflow, it takes effect once it is on `master`, and then
covers all branches.

To do the same by hand, use "Re-run all jobs". Restarting a single job starts a
new attempt, and no other job can be restarted until that attempt finishes.

## Exclusions

Edit [exclude.nix](./exclude.nix) to remove CI jobs by their original flake
output path. `*` matches one complete attribute component, for example:

```nix
[
  "packages.*.some-package"
  "packages.aarch64-linux.another-package"
  "checks.aarch64-darwin.some-check"
  "homeConfigurations.user@host"
  "nixosConfigurations.some-host"
  "darwinConfigurations.some-mac"
]
```

Packages and checks marked `meta.broken = true` are omitted automatically,
including `sddm-theme-corners` and `illogical-impulse`. Metadata is inspected
after name exclusions and before forcing derivation paths.
The installer exclusion from `garnix.yaml` is retained. `gtkrc-reload` is also
explicitly excluded because its deprecated Gtk2 dependency fails evaluation.
A broken dependency or an evaluation error does not necessarily mark the
package itself as broken. Remove the entry when the package is repaired.

An exclusion removes the standalone CI job, not dependencies of other selected
outputs. It does not remove anything from the public `packages` or configuration outputs.
Configurations are excluded before evaluating their build outputs, so an
excluded configuration may be broken. Package discovery still uses the
existing loader's platform metadata filtering, which evaluates packages.

Inspect the selected package names locally with:

```sh
nix eval --json .#ciJobs.packages --apply 'builtins.mapAttrs (_: builtins.attrNames)'
nix eval --json .#ciJobs.nixosConfigurations --apply builtins.attrNames
```

New files must be added to Git before ordinary Git flake commands see them.
During development, use `path:.#ciJobs` to include untracked files.

## Cache reuse

After Hestia evaluates once, `ci/matrix.py` queries each platform's pending
configuration derivations with `nix-store --query --requisites`. This reads
the already-instantiated transitive build dependency graph; it performs no
builds or additional flake evaluation.

Packages/checks whose exact `.drv` paths occur in that graph run in the
prerequisite matrix. Configurations wait for that matrix and its Hestia cache
uploads. All remaining packages/checks run independently, so configurations
do not wait for them. Cached jobs are always omitted by Hestia.
Configurations can then start immediately when all their
prerequisite packages are cached, and packages needed only by cached
configurations do not cause waits.

Both matrices still contribute to `Nix CI result`. An independent package
failure fails CI while allowing configuration builds to proceed. Linux
configurations can start while Darwin packages are still building, and the
two Linux architectures also progress independently.

Matching uses derivation paths rather than package names: a configuration's
override only matches a standalone package if their derivations are identical.
For a Hestia group, every installable is checked; the whole group becomes a
prerequisite if any member is needed. Configurations can then substitute
matching packages from the cache while each output keeps its own matrix job.

Repository-specific test wiring lives in `tests/flake-module.nix`, explicitly
imported by `flake.nix`. All tests are exposed as flake checks and run through
the same build matrix:

- The Nix expression tests in `tests/ci.nix` and `tests/loading.nix` run through
  nix-unit. nix-unit compares evaluated Nix values with their expected values.
- `checks.<system>.ci-helpers` runs all Python helper tests with Nix-provided
  Python, Bash, and Git. Standard-library `unittest` discovers every
  `tests/test_ci_*.py` module, including backfill and workflow guard tests.
  Guard tests invoke the same shell scripts as Actions; they do not parse YAML.
  The check's source contains only the CI Python/shell helpers and their tests.
- Mage owns its edit/decrypt integration test as `passthru.tests.integration`;
  `tests/mage.nix` supplies real agenix/age and stubbed Nix/1Password metadata.
  The flake exposes that package test as `checks.<system>.mage` for CI discovery.
  This is a runtime integration test, so it runs as a derivation rather than
  inside nix-unit's evaluator.

Run them together with `nix flake check`, or select a runtime suite with
`nix build .#checks.<system>.ci-helpers` or `nix build .#checks.<system>.mage`.
For a quick Python-only run without Nix, use
`python3 -m unittest discover -s tests -p 'test_ci_*.py'` with Bash and Git available.
Python tests have no separate Actions job; their flake check contributes to
`Nix CI result`, and Hestia can reuse a successful result until its inputs change.

Shared uncached dependencies can still be built by multiple concurrent jobs
within a phase. Packages overridden by a configuration also have different
store paths and need separate builds. Hestia's `meta.hestia.group` can group
related derivations onto one runner if that becomes costly; the group name
must be unique per system. Building all outputs for a system together would
avoid concurrency duplicates completely, at the cost of parallelism.

Hestia excludes paths signed by `cache.nixos.org-1` or
`nix-community.cachix.org-1`, including when uploading derivation closures.
The exact key-name allowlist lives in `hestia.upstreamCacheKeyNames` in
[`ci/cache.nix`](./cache.nix) and is passed to every Hestia instance. Explicit
key names replace Hestia's default list, so retain the NixOS key when
adding another cache. The filter uses signatures present in the local
store; it does not probe arbitrary caches for unsigned paths.

The eval job enables `filter-drv-closures`, and build jobs use
`hestia prefetch` to fetch omitted references from the upstream substituters
before importing Hestia's part. This is the behavior added by
[Hestia PR #136](https://github.com/Mic92/hestia/pull/136); without that
option, registered derivation closures bypass upstream filtering.
Existing unfiltered cache entries remain until they are garbage-collected.
Before scheduling uncached builds, evaluation requires a positive committed
Hestia manifest version. Hestia otherwise treats registration/drain failures as
warnings, but our checkout-free build jobs require that handoff. Failure aborts
evaluation with a request to rerun it. A committed manifest cannot prevent later
cache eviction; missing derivations during prefetch also require reevaluation.
The workflow accepts the flake's Nix configuration and sets up its
additional Nix Community cache in build jobs too; no account or cache
secret is needed.

The daily `hestia-gc.yml` workflow collects unused cache data on the default
branch. It can also be run manually, including in dry-run mode. GitHub's
default Actions cache quota is shared across all systems, so large desktop
or OS closures may still cause eviction. Hestia's cache is available inside
GitHub Actions only.

## Private niks3 uploads

Successful build jobs also push their output closures to the private OVH
cache through azurite's HTTPS upload API. The hostname, derived URL, and
repository/ref allowlists live in
[shared/nix-cache.nix](../shared/nix-cache.nix). These remain shared because
the niks3 server enforces the same upload policy. `ci/cache.nix` imports
that configuration and adds the Hestia settings. The eval job reads it
and includes the URL and upload decision in `build-config`; build
jobs still need no checkout or flake evaluation.

The initial policy permits `push` and `workflow_dispatch` on
`refs/heads/master` in `Cu3PO42/gleaming-glacier`. PRs and other refs build
with Hestia without private-cache uploads. The server enforces the same
repository, ref, and event claims using GitHub OIDC. CI has only the
`write` scope, and needs no API token, S3 credentials, or signing secret.

`Mic92/niks3-action` installs the upload client and supplies a renewable
OIDC token script with `skip-push: true`. Hestia retains the post-build
hook. After a successful build, `nix build --print-out-paths` supplies all
outputs (including grouped jobs) to an explicit `niks3 push`.
An upload failure fails that job. Failed builds retain Hestia's intermediate
caching but do not push their partial outputs to niks3.

`ci/nix-eval-jobs.sh` preserves Hestia's `--check-cache-status` argument and
saves the same evaluation's JSON lines. `ci/cached_outputs.py` extracts all
outputs of derivations marked `isCached`, including multi-output packages,
and deduplicates them. These outputs do not get individual build jobs.

On upload-enabled runs with cached outputs, one additional job, `Upload
cached outputs to niks3`, runs alongside the build matrix. `ci/backfill.py`
first queries niks3's bulk `/api/objects/present` endpoint in chunks of 500
roots. This checks complete uploaded closures and refreshes their GC retention;
it does not merely check for individual objects. The endpoint is available in
the locked niks3 server and accepts CI's existing OIDC write scope.

Only missing roots are restored from Hestia or upstream caches and uploaded.
Restoration proceeds in batches of four roots, with local Nix garbage collection
after each successful upload. A single batch's closures must still fit on disk,
but closures from previous batches do not accumulate. API errors fail the job;
they are never treated as cache hits. Transient request failures are retried.
The job checks out its helper without reevaluating the flake. Substitution works
for all three platforms on a single Linux runner; local and remote builds are
disabled. Runs with no cached outputs need no extra upload job. Freshly built
outputs are still uploaded by their own build jobs, so the additional job only
downloads missing outputs omitted from the matrix.

Restoration or upload failure fails `Nix CI result` and blocks promotion.
If a cached output is evicted before restoration, the uploader fails rather
than attempting to build another platform's output. Rerunning evaluation
can then schedule the missing build. The uploader needs disk space for the
current batch's closures, and niks3 deduplicates overlapping uploaded content.

Hestia uses GitHub's branch-scoped cache access: a run can read its current
scope and the default branch's scope; PR runs can also read their base branch.
PR writes stay in their PR scope. Hestia additionally maintains per-branch,
per-system roots for garbage collection; those roots are not upload receipts.
See [GitHub's cache access rules](https://docs.github.com/en/actions/reference/workflows-and-actions/dependency-caching#restrictions-for-accessing-a-cache)
and [Hestia's roots](https://github.com/Mic92/hestia/tree/v3#roots).

Even a default-branch Hestia hit does not establish that niks3 has the output.
Hestia caches intermediate dependencies and retains build results independently
of whether our later explicit niks3 push succeeds. An interrupted or failed
upload can therefore leave a reusable Hestia entry without a corresponding
niks3 upload. Older entries can also predate uploads, and niks3 has its own
garbage collection. Cache-status checks can find upstream outputs too.
The additional upload job repairs that gap without starting a build job for
each cached derivation. Branch isolation alone would not establish upload success.

The niks3 uploads deliberately keep complete runtime closures, including
dependencies available from upstream caches. Existing objects/NAR content
in our cache are deduplicated; Hestia's upstream filter does not apply to
these uploads. This keeps the pinned upstream client and its GC model
without maintaining a fork. Storage use can be measured after the initial
fill and subsequent nixpkgs updates; see
[measuring storage](../hosts/nixos/azurite/README.md#measuring-storage).

Hestia v3 has no native niks3 upload integration. Its
[storage-backend discussion](https://github.com/Mic92/hestia/issues/135)
points to Hestia beta's separate S3/OCI/WebDAV format. niks3's
[upstream-filtering PR #463](https://github.com/Mic92/niks3/pull/463)
was closed without merging: upstream deliberately retains full closures,
including dependencies that another cache could later garbage-collect.

Cache reads remain private and use the existing per-host S3 credentials;
the upload API is not a read substituter. Before enabling uploads, create
the subdomain's DNS record and deploy azurite's Caddy and OIDC
configuration. See [azurite's setup guide](../hosts/nixos/azurite/README.md).
When changing the hostname or allowlists, deploy the server before running
CI with the new settings.

## Deployment branch

After `Nix CI result` succeeds on an upload-enabled `master` push or manual
run, the `Advance deploy branch` job creates or fast-forwards `deploy` to
that run's exact commit. It waits for all selected builds and private-cache
uploads. Deploying from `deploy` therefore selects a revision whose selected
CI outputs and runtime closures have been uploaded to the private cache.
The exclusions above still apply, and later cache deletion can remove those
objects.

Only the promotion job has `contents: write`. `ci/promote-deploy.sh` checks
that the tested commit remains in `master` history and uses a normal push.
Rerunning an older commit leaves an already newer `deploy` unchanged;
divergent history or a conflicting concurrent update fails without rewriting
the branch. Repository rules must permit this job's `GITHUB_TOKEN` to create
and fast-forward `deploy`.

Pushes to `deploy` are excluded from CI. GitHub also
[does not start push workflows for pushes made with `GITHUB_TOKEN`](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow).
Machines or deployment tools can follow `deploy`; this workflow only advances
the branch and does not switch any machines itself.

`garnix.yaml` remains independent: disable the Garnix integration separately
if GitHub Actions is intended to replace it.

## Dependabot flake auto-merge

`dependabot-automerge.yml` runs on completion of the PR workflows `Nix CI`
and `Verify action lockfile`. It checks the current PR through GitHub's API
and squash-merges it only when:

- The author is `dependabot[bot]`, the PR is open and ready for review, and
  both branches belong to `Cu3PO42/gleaming-glacier` with `master` as the base.
- The complete paginated file list contains exactly one modified root
  `flake.lock`, with no added, removed, or renamed files.
- The latest PR run of each workflow succeeded for the current head and base.

The helper rechecks eligibility before merging and pins the merge request to
that head SHA. GitHub still enforces repository merge rules and required
reviews; the helper never bypasses them. Unrelated Dependabot updates require
manual merging. A changed base or head needs fresh successful PR runs.

This privileged `workflow_run` job checks out only the trusted default-branch
revision. It does not execute PR code, use PR caches, or download PR artifacts.
It uses `GITHUB_TOKEN` with contents/pull requests write permissions for the
merge, and actions write permission to dispatch `Nix CI` on master afterwards.
The explicit dispatch is necessary because merges made with `GITHUB_TOKEN`
do not start push workflows. Master CI uploads to niks3 and advances `deploy`
through the existing gates. Repository-level auto-merge and extra credentials
are not needed.

If merging succeeds but dispatch fails, rerun the auto-merge workflow: it can
recognize an already merged eligible PR merged by `github-actions[bot]` and
retry master CI dispatch. A master CI failure uses the normal CI rerun path.
The auto-merge workflow must reach the default branch before GitHub can run it;
it applies to subsequent PR workflow completions (including reruns).
