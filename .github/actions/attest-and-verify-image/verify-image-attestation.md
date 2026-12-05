# verify-image-attestation.sh

## What this does

Checks that a container image in GHCR carries a GitHub artifact attestation
(SLSA build provenance) signed by the expected workflow of the named repository,
run from `refs/heads/main` on a GitHub-hosted runner. It wraps
`gh attestation verify` and fixes every identity flag, so a caller can only
choose the image and which workflow it expects.

```sh
read -r IMAGE     # the image by digest: registry/name@sha256:, then 64 hex digits
read -r REPO      # the repository that built it, as owner/repo
read -r WORKFLOW  # the workflow it expects, as owner/repo/.github/workflows/file.yml
./verify-image-attestation.sh "$IMAGE" "$REPO" "$WORKFLOW"
```

Add `--bundle-from-oci` as a fourth argument to read the bundle from the image
instead of the GitHub API (below).

Exit 0 means verified. Any other exit means do not trust the image.

Without `--bundle-from-oci` the attestation is fetched through the GitHub API,
which needs a real `GH_TOKEN` or `GITHUB_TOKEN`; the script refuses before `gh`
runs when neither is set. With `--bundle-from-oci` the signed bundle is read from
the image's own registry entry and no GitHub API call is made. `gh` still refuses
to start without a non-empty token, so when neither `GH_TOKEN` nor `GITHUB_TOKEN`
is set the script sets `GH_TOKEN` to one fixed placeholder that is not a
credential. A real token already set is left alone. The placeholder is never
printed. Offline, the probe test proves this path; the live run on a host with no
token is still to do.

## Why it is strict

- A reference that is not `name@sha256:<64 hex>` is refused before `gh` runs. A
  tag can be moved after it is checked; a digest cannot.
- The signer is a workflow path inside the named repository. The check does not
  accept "any workflow of the repository".
- The source ref is `refs/heads/main`, the OIDC issuer is GitHub Actions, and
  self-hosted runners are denied.
- A missing argument, an unknown option or any `gh` failure is a non-zero exit.

## Wrong-identity check

`prove-wrong-identity-rejected.sh` runs after the real verifies pass on
the same image. It requires a wrong signer (the signer with `.sabotage`
appended) to be refused through both paths, and refused for the identity. A
refusal counts when gh prints one of `no matching CertificateIdentity`,
`Subject Alternative Name` or `Policy verification failed`, or the live wording
below. The first three were read from the local gh 2.97 binary, not from a live
run.

The live wording comes from a live failing run on `main`,
[run 41728033706](https://github.com/branchLeft/ghost-platform/actions/runs/41728033706).
gh printed `Error: verifying with issuer "sigstore.dev"`, then the verify script
printed `no valid attestation for <image> from <wrong signer> on refs/heads/main`.
The verify script prints that last line for every gh failure, so it counts only
with the verifying line before it. A token, Sigstore or network fault prints the
last line too, and must fail the check rather than pass as a rejection.

## Identities

This directory holds no register of images or signers. Each publishing
repository passes its own signer as a literal in the workflow that calls the
action, and the host holds the matching register. The signer is always
`<owner>/<repo>/.github/workflows/<file>.yml` of the repository that builds the
image, so a repository that renames its publish workflow changes the identity
the host must expect.

The test for this script is `test-verify-image-attestation.sh` in this
directory.
