# ADR-0154: A pinned private engine for Assess Surface Accuracy

**Status:** Proposed

**Date:** 2026-12-25

## Context

The owner approved adding checkpoint assessments to the AutoGIS Pro toolbox while preserving the independent Surface Accuracy 0.9.1 project. CompareDroneSurfaces measures change between surfaces. Its input contract and purpose differ from a surveyed checkpoint assessment. AutoGIS base installations must still work without Pro or optional analytical libraries.

## Decision

Keep the standalone tagged Git release as the canonical source. Build a separate private wheel from the approved commit's Git objects. Package the unchanged engine modules under an isolated name. Extract its native Assess class with one package-relative pipeline import and omit the standalone path bootstrap. Verify a pinned content digest covering both the engine and that binding. The AutoGIS wheel ships its own toolbox and thin adapter, and never fetches an engine at install or execution time. Require the expected version, files and loaded module origins. Fail this tool clearly when unavailable. Use the existing Pro clone with no dependency upgrades.

Register AssessSurfaceAccuracy as LOCAL and draft. The CLI redirects, the Pro entry records its run and returns the native manifest. Do not widen readiness across sites. Keep all report and sampling behavior in the upstream release. Explicit layouts, XYZ mapping, coordinate declarations and raw samples bypass the RTK importer. Use no filename inference or intermediate rounded export.

## Consequences

Users install two wheels to enable this optional tool. Updates require a new reviewed upstream release, pin and digest, rebuilt companion and parity run. No third-party redistribution license is inferred. Keep the companion local under the owner's existing authorization. No wheel, source archive, synthetic run or private path belongs in the AutoGIS commit.

## Alternatives considered

Vendoring creates a second maintained source. Importing a checkout by path couples machines and risks stale modules. An ordinary public package dependency implies publication and an external installation channel.

## Related decisions

[ADR-0006](0006-pyt-toolbox-as-primary-ui.md), [ADR-0145](0145-pyt-bodies-in-toolbox-core.md) and [decision log](logs/2026-12-25-agent-decisions.md).
