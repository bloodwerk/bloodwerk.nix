# Optional signed binary cache assessment

Status: P2 analysis only. No cache, signing key, trust setting or workflow publishing was enabled.

Blood compiler packages and generated builder outputs are ordinary Nix store paths and can use an existing trusted substituter. A public Bloodwerk cache would improve download time for Linux x86_64/aarch64 compiler archives and repeated builder fixtures, but it adds trust and operational risk.

## Requirements before adoption

- Use Nix-compatible signed narinfo generation (`nix-key`/secret key) and serve only content-addressed derivations built by reviewed CI. Never accept untrusted uploads.
- Publish the public key through an explicit opt-in documented in README. Do not add `extra-trusted-public-keys`, require users to trust a new cache, or override existing trust configuration without maintainer approval.
- Keep signing secrets only in a protected environment or dedicated signing service with least-privilege permissions. Build jobs must not receive the private key; upload jobs should receive only closed nar archives plus metadata from isolated runners.
- Support key rotation with overlapping public keys and a documented removal date. Revoke a compromised key by stopping uploads, rotating keys and publishing new signatures; existing store paths remain content-addressed.
- Retain provenance (commit, manifest pins, derivation hashes, CI job) beside cache entries and periodically rebuild signed outputs without substituters before publishing. Do not cache user-uploaded/PR artifacts or execute untrusted PR code with signing credentials.
- Measure storage/egress cost; paid infrastructure requires explicit authorization.

## Recommendation

Defer until native x86_64/aarch64 CI is green, release workflow credentials are reviewed and a maintainer approves infrastructure. Users can already configure any private binary cache themselves using standard Nix trust settings.
