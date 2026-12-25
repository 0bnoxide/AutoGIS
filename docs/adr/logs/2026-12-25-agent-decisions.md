# Agent decisions for 2026-12-25

## Surface Accuracy packaging

**Decision** Use a separately built, local-only, versioned companion wheel. Reuse the released parameter class as well as the numerical and report modules.

**Reasoning** The approved release has no installable distribution or explicit license for public redistribution. A pinned build keeps one authoritative source and avoids ambiguous global accuracy imports. Base users need no analytical stack or package index access for this feature.

**Revisit if** The standalone maintainer publishes an approved distribution or a new upstream release. Recheck the pin, binding, licensing and synthetic results before upgrading.
