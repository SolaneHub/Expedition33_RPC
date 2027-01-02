# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [v2.9.7] - 2027-01-02

### Changed
- Added AST architectural invariant `test_no_private_symbol_patching_in_tests` forbidding private symbol patching in `tests/`.
- Added `FakeSaveReader` and `FakeBridgeProvider` harness fakes and refactored core, detection, concurrency, and updater tests to avoid private patching and `MagicMock` scaffolding.
- Extracted `_LuaBridgeSession` in Lua bridge E2E tests and extended `ue4ss_driver.lua` to cover checkpoint updates, multi-enemy encounters, Endless Tower trials, and recovery.
- Ignored local `.codegraph/` artifacts in `.gitignore`.

## [v2.9.6] - 2026-12-31

### Changed
- Enabled stricter Ruff and Pyright checks (including `reportImportCycles`) and resolved findings across `src/`, `tools/`, `.github/scripts/`, and `tests/`.
- Consolidated architecture diagram, frozen dependency, and version parity checks into `tests/ci/test_repo_invariants.py` and relocated `test_run_matrix.py` under `tests/ci/`.
- Extracted Lua contract/driver harness scripts under `tests/harness/lua/` and subprocess test helpers into `tests/harness/subprocess_helpers.py`.
- Linked Privacy Policy and Terms of Service in `README.md` and synced the dependency-policy test reference in `docs/ARCHITECTURE.md`.

## [v2.9.5] - 2026-12-31

### Changed
- Pinned GitHub Actions to full commit SHAs across CI and release workflows and added Python CodeQL analysis.
- Simplified release artifacts to publish `Expedition33_RPC.exe` with native GitHub SHA-256 digests, build provenance attestations, and optional VirusTotal links (`env.VT_API_KEY`).
- Removed Prettier/VS Code formatter configs and enforced canonical 2-space UTF-8 formatting for `game_data.json` via tests.
- Consolidated Discord/core unit and integration tests, strengthened fuzz coverage, and added Lua bridge end-to-end and hot-path latency guards.

## [v2.9.4] - 2026-12-29

### Changed
- Relocated `build_exe.py` under `tools/` and moved architecture/legal documentation under `docs/` with synced references (`8b04d99`, `24f7572`).
- Added monthly Dependabot configuration and auto-merge workflow, and updated `astral-sh/setup-uv`, `ruff`, `pytest`, and `pillow` (`12.3.0` → `13.0.0`).
- Added optional `registry` dependency injection parameter to `core/startup.py` helpers for isolated testing.
- Consolidated clock-decoupling AST invariants and trimmed redundant test assertions across unit, integration, e2e, and UI suites.

## [v2.9.3] - 2026-12-26

### Changed
- Removed unused optional constructor parameters from `GameDetector` (`target_process_names`, `steam_resolver`) and `DiscordIPCClient` (`sleeper`).
- Added the `slow_integration` pytest marker to separate slower subprocess/concurrency/fuzz tests from the `fast` tier and scoped `fast` Pyright checks to `src/` (`tools/run_matrix.py`, `pyproject.toml`).
- Moved `SequencedHttpOpener` and response `headers` into `tests/harness/fake_services.py` and trimmed redundant test cases across CI, core, integration, and UI suites.

## [v2.9.2] - 2026-12-19

### Fixed
- Made `SingleInstanceLock.acquire` idempotent on Win32 (`5ab5adc`).

### Changed
- Included integration tests in the `fast` verification matrix tier (`tools/run_matrix.py`, `AGENTS.md`).
- Removed unused `@runtime_checkable` decorators from `Protocol` definitions in `core` and `detection`.
- Consolidated CI, core, detection, integration, and UI test suites and removed redundant `tests/harness/` unit files.

## [v2.9.1] - 2026-12-17

### Changed
- Enabled Ruff `C901`, `S110`, `S112`, and `PLW0603` checks in `pyproject.toml` and refactored `src/` modules (`core`, `detection`, `integrations`) and `tests/` to comply.
- Added tag-vs-`_version.py` mismatch validation in `.github/scripts/release_artifacts.py` and Lua tick lifecycle CI verification in `tests/ci/test_bridge_zip_parity.py`.
- Updated `AGENTS.md` and `ARCHITECTURE.md` to reflect current lint gates, `SingleInstanceLock`, and lazy `game_data` caching.

## [v2.9.0] - 2026-12-17

### Changed
- Upgraded minimum Python runtime and toolchain target from `3.12` to `3.14` across `pyproject.toml`, `.python-version`, CI/release workflows, `uv.lock`, and documentation.
- Adopted Python 3.14 syntax (PEP 758 unparenthesized multi-exception `except` clauses and simplified `Generator` type annotations) across `src/`, `tests/`, and `.github/scripts/`.

## [v2.8.4] - 2026-12-17

### Changed
- Enabled Ruff `ALL` and Pyright `strict` mode in `pyproject.toml`, and aligned `src/`, `tests/`, `tools/`, and `build_exe.py` with the stricter lint and type-checking rules.

## [v2.8.3] - 2026-12-17

### Core, Detection & Discord IPC Hardening
- **Unified Constructors & Game Data Caching (`core.orchestrator`, `core.presence`, `detection.detector`, `detection.game_data`)**:
  - Removed `OrchestratorConfig`/`OrchestratorDeps`/`DetectorConfig` wrapper bundles in favor of direct keyword/dependency injection constructors.
  - Replaced `.__class__` module proxy mutation in `game_data.py` with PEP 562 `__getattr__`, single-copy `_get_snapshot()` caching, and an O(1) Endless Tower boss index.
- **Discord Idle-Standby & Tray Worker Helper (`integrations.discord_rpc`, `ui.tray_app`)**:
  - Enforced idle-standby (`IDLE_PRESENCE_STATE`) to skip pipe-probing when idle, replaced string fingerprints with structured `PresenceFingerprint` tuples, and enforced `MAX_FRAME_LENGTH` on frame encoding.
  - Extracted `_spawn_named_worker` in `ExpeditionTrayApp` for bridge install/toggle workers.

### CI Gates & Test Harness Migration
- **Architectural & Lua Gates + Harness Consolidation (`tests/ci/`, `tests/core/`, `tests/detection/`, `tests/integrations/`, `tests/unit/`, `AGENTS.md`, `ARCHITECTURE.md`)**:
  - Added CI checks prohibiting `.__class__` assignments in `src/`, verifying `DiscordFrameCodec.encode` size caps, and validating `bridge/scripts/main.lua` syntax via `luac`/`lua`.
  - Migrated mock-heavy unit/integration tests onto deterministic test harnesses and `monkeypatch`, and aligned `AGENTS.md` and `ARCHITECTURE.md`.

## [v2.8.2] - 2026-12-03

### CI, Release Pipeline & Quality Gates
- **Testable Release Script & Lua Runtime Gate (`.github/scripts/release_artifacts.py`, `.github/workflows/release.yml`, `.github/workflows/ci.yml`, `tests/ci/`)**:
  - Extracted inline SHA-256 checksum and release-notes generation into `.github/scripts/release_artifacts.py` with dedicated CI test coverage (`tests/ci/test_release_artifacts.py`).
  - Added Lua installation and `REQUIRE_LUA_RUNTIME=1` enforcement to `release.yml`, enabled `--strict-sla` in both CI and Release workflows, and added an AST gate ensuring every test declares an explicit tier marker (`unit`, `integration`, `ci`, or `soak`).
  - Optimized `tools/run_matrix.py` to invoke active venv tools directly, removed the redundant `tools/pre_commit.py` wrapper, and aligned `pyproject.toml` classifiers with the Python 3.12 CI matrix.

### Platform Backoff & Test Harness Consolidation
- **Adaptive Pipe Polling & Behavioral Harnesses (`core.platform`, `tests/harness/`, `tests/detection/`, `tests/core/`)**:
  - Replaced fixed 1 ms polling in `peek_named_pipe_ready()` with deadline-clamped adaptive backoff (`1 ms` to `15 ms`).
  - Wired `TelemetryContentionSimulator` into deterministic contention integration tests and migrated mock-heavy tests in `test_detector.py`, `test_core_lifecycle.py`, and `test_settings.py` onto public contracts and existing test harnesses.

## [v2.8.1] - 2026-12-02

### Discord IPC Hardening & Configuration Bundles
- **Lock-Free IPC Connect & Handle Leak Fix (`integrations.discord_rpc`, `core.orchestrator`, `detection.detector`, `ui.tray_app`)**:
  - Decoupled `DiscordIPCClient.connect()` from holding the lock across blocking I/O and fixed a handle leak on concurrent connect/close races.
  - Introduced `OrchestratorConfig`, `OrchestratorDeps`, and `DetectorConfig` bundles and pruned the dead sentinel.

### Test Suite Consolidation & PR SLA Restoration
- **Behavioral Harnesses & Lua Runtime Gate (`tests/harness/`, `tests/core/`, `tests/detection/`, `tests/integrations/`, `tests/ui/`, `tests/e2e/`, `tests/ci/`)**:
  - Consolidated behavioral test suites, enforced the `REQUIRE_LUA_RUNTIME=1` gate, and restored `--tier pr` SLA compliance.

### CI Matrix & Workflow Improvements
- **Pure-Python Checks, Lua CI & Windows Soak (`.github/workflows/ci.yml`, `tools/run_matrix.py`, `tools/verify_game_data.py`, `tests/unit/test_run_matrix.py`)**:
  - Added Lua CI runtime and Windows soak verification, replaced the `npx prettier` check with a pure-Python check, and removed the orphan `tools/generate_discord_preview.py` script.

### Architecture Documentation
- **Docs Alignment (`AGENTS.md`, `ARCHITECTURE.md`)**:
  - Aligned `AGENTS.md` and `ARCHITECTURE.md` with Lua write semantics and the release verification matrix.

## [v2.8.0] - 2026-12-02

### Windows-Only Runtime & Discord Error Handling
- **Runtime Pruning & IPC Error Unification (`detection.steam_resolver`, `integrations.discord_rpc`)**:
  - Pruned Linux/Proton runtime paths from `steam_resolver.py` to align with the Windows-only runtime contract.
  - Unified Discord IPC error handling in `discord_rpc.py`.

### Modular Decomposition & OrchestratorStatus
- **Detector Decomposition, Updater Simplification & UI Adoption (`detection.bridge_provider`, `detection.language_reader`, `detection.detector`, `core.orchestrator`, `integrations.updater`, `ui.tray_app`)**:
  - Extracted `bridge_provider.py` and `language_reader.py` from `detector.py` into dedicated modules.
  - Simplified `AppUpdater` and adopted `OrchestratorStatus` across `core.orchestrator` and `ui.tray_app`.

### Settings Schema, UE4SS Pinning & Lua Contract Verifier
- **Configuration & Bridge Integrity (`core.settings`, `tools/build_bridge_zip.py`, `tests/harness/bridge_contract_verifier.py`)**:
  - Added `schema_version` to `core.settings`.
  - Added UE4SS SHA-256 pinning and a Lua runtime contract verifier (`bridge_contract_verifier.py`).

### Test Harness Consolidation
- **Behavioral Harnesses (`tests/harness/`, `core.app`, `core.smoke`)**:
  - Consolidated Discord and save harnesses (`discord_pipe.py`, `game_session.py`, `orchestrator_chaos_harness.py`, `telemetry_contention_simulator.py`), removed `discord_transport_mock.py`, and decoupled internal test patching.

### Verification Matrix & CI/Release Workflow Unification
- **4-Tier Matrix & GitHub Actions (`tools/run_matrix.py`, `tools/pre_commit.py`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`)**:
  - Enforced `--strict-sla` in `run_matrix.py`, reclassified CI/soak tiers, removed `tools/verify_save_reader_dormancy.py`, and unified CI and Release GitHub workflows.

### Architecture Documentation
- **Docs Alignment (`AGENTS.md`, `ARCHITECTURE.md`)**:
  - Aligned `AGENTS.md` and `ARCHITECTURE.md` with the Windows-only runtime and consolidated contracts.

## [v2.7.0] - 2026-11-25

### Bridge Mod Source & Deterministic Packaging Parity
- **Lua Source Tracking & Repack Tooling (`bridge/scripts/main.lua`, `tools/build_bridge_zip.py`, `tests.ci.test_bridge_zip_parity`)**:
  - Tracked `bridge/scripts/main.lua` in-repository as the single source of truth for the UE4SS Combat Bridge mod.
  - Introduced `tools/build_bridge_zip.py` (`--check` / `--rebuild`) to deterministically repack and verify `src/expedition33_rpc/assets/bridge.zip` with fixed timestamps and SHA-256 preservation of binary assets.
  - Updated `bridge_installer.py` to preserve third-party UE4SS mods in `mods.txt` during installation and uninstallation.

### Core, Detection & Concurrency Hardening
- **Platform I/O & Immutable Game Data (`core.platform`, `detection.save_reader`, `detection.game_data`, `detection.detector`, `detection.steam_resolver`)**:
  - Centralized non-blocking Win32 `0x7` shared binary file reads (`open_file_shared_binary`) and Discord pipe opening (`open_discord_pipe`) in `core.platform`.
  - Refactored `detection.game_data` to expose frozen `MappingProxyType` snapshots with deterministic cache clearing.
  - Hardened `core.smoke`, `core.startup`, `detection.steam_resolver`, and `detection.timer_tracker` clock/path handling.
- **IPC Framing, Updater Security & Lock Isolation (`integrations.discord_rpc`, `integrations.updater`, `core.orchestrator`, `ui.tray_app`)**:
  - Enforced `MAX_FRAME_LENGTH` (1 MiB), strict `<II` header validation, read timeouts, and `evt="ERROR"` handling in `DiscordIPCClient`.
  - Added strict GitHub release URL validation (`validate_release_url`) and generation-based background cancellation in `AppUpdater`.
  - Separated `_bridge_io_lock` and `_bridge_lock` with lock-free subscriber snapshot dispatch in `AppOrchestrator`, added `_menu_lock` in `ExpeditionTrayApp`, and pruned residual re-exports in `ui.presentation`.

### 4-Tier Verification Matrix, Behavioral Tests & CI Soak Suite
- **Verification Matrix & CI Workflows (`tools/run_matrix.py`, `tools/pre_commit.py`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`)**:
  - Introduced the cross-OS 4-tier verification matrix (`fast`, `pr`, `release`, `soak`) with per-step timing and SLA reporting.
  - Expanded CI with cross-OS Pyright (`Windows` and `Linux`), bridge zip parity verification, scheduled/main soak runs, and `release.yml` parity with `_version.py` and headless `PYSTRAY_BACKEND=dummy`.
- **Behavioral, Adversarial, Fuzz & Dormancy Suites (`tests/`)**:
  - Refactored core, integration, detection, and tray test suites to deterministic behavioral contracts via `tests/harness/` (`fs_audit.py`, `fuzz_generators.py`, chaos and adversarial IPC harnesses) and added version parity enforcement (`tests/ci/test_version_parity.py`).

## [v2.6.0] - 2026-11-22

### 6-Tier Acyclic Architecture & Domain Decoupling
- **Architectural Layering & Pure Domain Decoupling (`_version.py`, `core.presence`, `ui.presentation`, `detection.game_data`)**:
  - Formally established the 6-Tier Acyclic Dependency Architecture (Tier 0: Primitives/Platform Leaves, Tier 1: Static Data, Tier 2: Normalization/Resolvers, Tier 3: Telemetry/State, Tier 4: Wire Presence/Protocols, Tier 5: Orchestration/App Shell).
  - Extracted `src/expedition33_rpc/_version.py` into Tier 0 as the single source of truth (SSOT) for `__version__`.
  - Relocated Discord Rich Presence formatters (`format_presence`, `build_presence_payload`, `format_location_name`, `get_presentation_strings`) from `ui.presentation` to `core.presence` (Tier 4), strictly prohibiting inward Core-to-UI layer dependencies.
  - Introduced typed module proxy `_GameDataModule(types.ModuleType)` in `detection.game_data` backed by memoized getters (`functools.cache`) for zero-overhead static asset introspection.

### Radical Feature Parsimony & Legacy Shim Elimination
- **Legacy Pruning & Clock Parameter Uniformity (`detection.compat_paths`, `detection.steam_resolver`, `detection.normalization`, `detection.detector`, `core.orchestrator`, `integrations.discord_rpc`)**:
  - Definitively deleted legacy compatibility module `src/expedition33_rpc/detection/compat_paths.py` and its legacy test suite.
  - Removed deprecated `DEFAULT_APP_ID` alias in `detection.steam_resolver` in favor of canonical `DEFAULT_STEAM_APP_ID`.
  - Removed legacy shim `is_menu_zone` in favor of canonical `is_main_menu` in `detection.normalization`.
  - Enforced uniform naming conventions for time domain injection across all core classes (`BridgeStateProvider`, `GameDetector`, `AppOrchestrator`, `DiscordRPCManager`), replacing ambiguous `time_provider` with explicit `monotonic_provider` and `epoch_provider`.

### Concurrency Hardening & Thread-Safe State Dispatch
- **Thread Synchronization & State Snapshot Isolation (`integrations.discord_rpc`, `ui.tray_app`, `integrations.updater`, `core.orchestrator`)**:
  - Introduced reentrant lock `_state_lock` in `DiscordRPCManager` to serialize concurrent IPC mutations and state queries.
  - Introduced `_tray_workers_lock` in `ExpeditionTrayApp` with deterministic worker thread joining (`timeout=0.5s`) during application shutdown.
  - Decoupled subscriber callback invocations in `AppUpdater` outside the lock critical section to eliminate reentrancy deadlocks.
  - Introduced slotted immutable `OrchestratorStatus` dataclass providing thread-safe, structured state snapshots.

### Strict Type Safety & Static AST Quality Gates
- **Automated Architectural Invariant Enforcement (`tests.ci.test_architectural_invariants`)**:
  - Activated 5 strict AST static analysis gates in `tests/ci/test_architectural_invariants.py`: full acyclic dependency graph verification, strict layer boundary isolation (no Core-to-UI imports), zero zombie shims or root `.spec` files, uniform clock provider parameter naming, and complete `time.monotonic()` decoupling in `AppOrchestrator.stop()`.

## [v2.5.0] - 2026-11-21

### Packaging SSOT & Entrypoint Consolidation
- **Packaging & Entrypoint Unification (`build_exe.py`, `core.app`, `core.startup`, `.gitattributes`)**:
  - Consolidated single canonical application entrypoint into `src/expedition33_rpc/__main__.py`.
  - Definitively eliminated legacy root `main.py` and deprecated manual PyInstaller `.spec` file.
  - Added `--specpath build` flag to `build_exe.py` to isolate build artifacts and prevent repository root pollution.
  - Updated non-frozen Windows autostart registry command string to `"{target_py}" -m expedition33_rpc`, guaranteeing robust execution in `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.

### Core Concurrency & Hot-Path Hardening
- **Hot-Path Polling & State Dispatch (`core.platform`, `core.orchestrator`, `ui.tray_app`, `integrations.updater`)**:
  - Replaced busy-spin polling loop with `time.sleep(0.001)` in Windows IPC `peek_named_pipe_ready` to prevent CPU contention.
  - Introduced granular synchronization with `_subscribers_lock` and `_bridge_lock` in `AppOrchestrator` for thread-safe listener mutations and concurrent dispatch.
  - Offloaded blocking bridge installation and uninstallation tasks from system tray UI event loop into dedicated daemon worker threads (`TrayToggleBridgeWorker`, `TrayInstallBridgeWorker`).
  - Implemented event deduplication for `UpdateState.CHECKING` notifications and dynamically configured `User-Agent` headers in `GitHubReleaseUpdater`.

### Radical Feature Parsimony & Legacy Shim Pruning
- **Domain Purity & API Streamlining (`detection.normalization`, `detection.steam_resolver`, `detection.detector`, `integrations.discord_rpc`, `core.settings`)**:
  - Refactored `normalization.py` to operate strictly on pure string predicates (`raw_zone`, `zone_name`), removing dynamic duck typing and cyclic `GameState` import dependencies.
  - Established canonical instance methods on `SteamCompatResolver` while converting `detection.compat_paths` into a backward-compatible thin delegator.
  - Pruned legacy parameter `now` from `detector.get_game_state` in favor of decoupled `now_monotonic` and `now_epoch` time domains with explicit `epoch_provider` injection.
  - Pruned deprecated `rpc`, `is_connected.setter`, and `update()` shims from `DiscordRPCManager`, and unified `SettingsService.__init__(path=...)` constructor contract.

### Strict Type Safety, AST Gates & Chaos Test Harness
- **Type Safety & Static CI Invariants (`pyproject.toml`, `tests.ci`, `tests.harness`)**:
  - Enforced zero unknown types with Pyright by activating unconditional `reportUnknownArgumentType = true` and `reportUnknownVariableType = true` on `src`.
  - Expanded AST static analysis CI gates verifying anti-busy spin compliance, normalization purity, strict monotonic/epoch clock decoupling, and packaging parity.
  - Introduced `telemetry_contention_simulator.py` and `orchestrator_chaos_harness.py` into test harness to deterministically stress-test telemetry ingestion contention and orchestrator thread-safety.

## [v2.4.0] - 2026-11-20

### New Features & Cross-Platform Architecture
- **Steam & Proton Prefix Resolution (`detection.steam_resolver`, `detection.compat_paths`, `integrations.bridge_installer`)**:
  - Introduced `SteamCompatResolver` SSOT unifying Steam root discovery, Valve Data Format (`libraryfolders.vdf`) parsing, Windows Registry detection, and Linux/Steam Deck Proton prefix mapping for App ID `1903340`.
  - Refactored `compat_paths.py` and `find_game_win64_directory` to delegate path resolution without redundant disk I/O.
- **Cross-Platform Single Instance Locking (`core.platform`, `tests.core`)**:
  - Implemented `SingleInstanceLock` encapsulating Windows Named Mutex (`CreateMutexW`) and POSIX `fcntl.flock` with context manager support, contention handling, and atomic lock file unlinking.

### Architecture & YAGNI Alignment
- **Radical Feature Parsimony & Multiplayer Pruning (`core.presence`, `integrations.discord_rpc`, `ARCHITECTURE.md`)**:
  - Definitively pruned speculative `party_id` and `party_size` fields from `PresencePayload` and outbound Discord IPC wire payloads, keeping a zero-overhead single-player wire footprint.
- **Settings State Encapsulation (`core.settings`, `tests.core`, `tests.e2e`)**:
  - Eliminated redundant `Settings` dataclass, encapsulating `_anti_spoiler` state directly within `SettingsService` with thread-safe `is_anti_spoiler_enabled()` accessors and atomic JSON writes.
- **Unified Orchestrator Callback Lifecycle (`core.orchestrator`, `ui.tray_app`, `src.expedition33_rpc`)**:
  - Unified subscriber management in `AppOrchestrator` via property-backed subscriber lists and explicit unsubscription callables.
  - Replaced dynamic `__getattr__` exports in package roots with explicit top-level imports and typed `__all__` definitions.

### Quality Assurance, Invariants & Test Harness
- **Clock Decoupling & Anti-Jitter Hardening (`detection.detector`, `detection.timer_tracker`, `detection.normalization`)**:
  - Decoupled `time.monotonic()` duration tracking from outbound epoch `time.time()` timestamps across `BridgeStateProvider` and `ZoneTimerTracker`, guaranteeing immunity from NTP time jumps.
  - Enforced strict `TypeGuard[GameState]` and structural pattern matching in `normalization.py`.
- **AST Architectural Invariant Enforcement (`tests.ci.test_architectural_invariants`)**:
  - Added static AST syntax tree tests verifying clock decoupling in detection, zero low-level OS module imports in domain logic, zero `time.sleep()` in `BridgeStateProvider`, and zero presence of `party_id`/`party_size`.
- **Test Harness Expansion (`tests.harness`, `tests.detection`)**:
  - Introduced `DualClockHarness` for deterministic multi-clock simulation, `DiscordFaultInjector` for simulating pipe latency and chunked transport, and `BridgeContractInspector` for offline Lua token verification.

### Documentation & Tooling
- **Architecture Diagrams & Directives (`docs/`, `tools/generate_diagrams.py`, `ARCHITECTURE.md`, `AGENTS.md`)**:
  - Regenerated SVG pipeline, state machine, and threading diagrams reflecting `SteamCompatResolver`, zero I/O jitter, and single-player wire layout.
  - Documented strict Pyright warning enforcement in `AGENTS.md`.

## [v2.3.7] - 2026-11-19

### Architecture & Refactoring
- **Discord RPC Client Retention (`integrations.discord_rpc`, `tests.integrations`)**:
  - Initialized `DiscordRPCManager._client` with default instance, tracked client injection via `is_injected_client`, eliminated redundant `_rpc` reference, and guaranteed retention of custom test doubles across disconnect and reconnection cycles.
- **Provider Protocol & Tray Constructor Pruning (`detection.detector`, `ui.tray_app`, `tests`)**:
  - Pruned speculative `*args: Any, **kwargs: Any` and unused parameter forwarding from `BridgeProviderProtocol.read_game_data` and `BridgeStateProvider.read_game_data` in accordance with Radical Feature Parsimony (YAGNI).
  - Removed obsolete `script_dir` parameter from `ExpeditionTrayApp.__init__`.

### Quality Assurance & CI Invariants
- **Automated AST Clock Decoupling Invariants (`tests.ci.test_architectural_invariants`)**:
  - Implemented static AST syntax tree analysis verifying that `time.monotonic()` is strictly prohibited from being forwarded to outbound Discord Rich Presence timestamps (`start_timestamp`, `timestamps`, `start`), and that `time.time()` is never used in orchestrator thread wait or deadline calculations.
- **Immutable Dependency Freeze Gate (`tests.ci.test_frozen_dependencies`)**:
  - Added unit test enforcing strict immutability of runtime dependencies (`pystray`, `pillow`, `psutil`) and development tooling (`pyinstaller`, `ruff`, `pyright`, `pytest`) in `pyproject.toml`.

### Documentation
- **Directives & Architectural Alignment (`ARCHITECTURE.md`, `AGENTS.md`)**:
  - Documented AST clock decoupling invariants, frozen dependency verification, and single-player presence scope in `ARCHITECTURE.md` and `AGENTS.md`.

## [v2.3.6] - 2026-11-19

### Quality Assurance & Test Harness
- **Fluent Binary Save Builder (`tests.harness`, `tests.detection`)**:
  - Introduced `SaveFileBuilder` fluent harness for synthetic Unreal Engine 5 `.sav` binary assembly, supporting configurable padding, property structs, and deliberate corruption modes.
  - Refactored `test_save_reader.py` across all test suites (regular, empty, truncated, and in-place modified save structures) to eliminate brittle hardcoded binary slices.
- **Contract Hardening & Deterministic Syntax Validation (`tests.core`, `tests.integrations`)**:
  - Added frozen contract assertions verifying exact Windows autostart registry keys (`RUN_KEY`, `APP_NAME`) and access flags.
  - Hardened Lua bridge syntax tests with deterministic offline assertions covering ASCII purity, forbidden non-Lua operators, block balance verification, and atomic file replacement semantics.
- **Platform SLA Calibration (`tests.detection`)**:
  - Adjusted 1000-cycle save reader dormancy test execution threshold to 8.0s on Windows to accommodate OS thread scheduling variance without relaxing zero-I/O safety invariants.

### Developer Experience & Tooling
- **Cross-Platform Pre-Commit Gate (`tools/pre_commit.py`, `AGENTS.md`)**:
  - Introduced universal `tools/pre_commit.py` runner executing Ruff linting, Ruff formatting checks, and unit tests with fail-fast semantics across all OS and shell environments.
  - Updated developer directives and pre-commit SLA guidelines in `AGENTS.md`.

## [v2.3.5] - 2026-11-11

### Performance & Ingestion Invariants
- **Telemetry Ingestion Engine (`detection.detector`)**:
  - Eliminated blocking `time.sleep` delays during contention retries in `BridgeStateProvider.read_bridge_status`, replacing them with immediate non-blocking attempts (up to 6 iterations) to protect the strict 2.0s polling cadence against jitter.
- **Save Reader Dormancy & Invariant Enforcement (`detection.save_reader`, `tests.detection`)**:
  - Enforced strict dormancy of `SaveFileReader` with zero disk I/O, zero `stat`, and zero `mmap` calls during active bridge telemetry (< 5.0s TTL).
  - Standardized semantic alias tokens to canonical English identifiers (`stonewave`, `flyingwaters`) and pruned non-canonical localized stop-words.

### Architecture & Refactoring
- **Public API & Contract Encapsulation (`integrations.discord_rpc`, `detection.game_data`, `detection.normalization`, `ui.tray_app`)**:
  - Encapsulated `DiscordIPCClient` and `DiscordRPCManager` properties (`transport`, `read_frame()`, `retry_failures`, `last_target_pid`, `client`), eliminating private attribute mutations in external consumers and test suites.
  - Promoted lazy catalog constants (`DEFAULT_MAIN_MENU_TOKENS`, `DEFAULT_TARGET_PROCESS_NAMES`, `LAZY_ATTRIBUTES`) and `get_main_menu_displays()` to public exports.
  - Promoted `prompt_folder_selection()` in `ExpeditionTrayApp` to a public method.
- **Radical Feature Parsimony (`core.settings`)**:
  - Pruned speculative `**kwargs` support from `SettingsService.update()`, strictly restricting configuration persistence to defined dataclass fields.

### Test Harness & Tooling
- **Unified Test Doubles (`tests.harness`)**:
  - Consolidated scattered protocol doubles into `fake_services.py` (`FakeBridgeInstaller`, `FakeStartupService`, `FakeUpdater`), exposing them via `tests.harness`.
  - Added `set_create_time()` to `FakeProcess` for deterministic PID recycling simulation.
- **Documentation & SLA Alignment (`ARCHITECTURE.md`, `AGENTS.md`, `pyproject.toml`)**:
  - Documented non-blocking ingestion and immediate retry semantics in `ARCHITECTURE.md`.
  - Formalized pre-commit and gatekeeper execution SLAs (Tier 1 < 3s, Tier 2 < 8s, Tier 3 < 15s) in `AGENTS.md` and `pyproject.toml` test markers.

## [v2.3.4] - 2026-11-10

### Bug Fixes & Reliability
- **Detection Engine & Process Lifecycle (\`detection.detector\`)**:
  - Detected PID recycling via process \`create_time()\` tracking, resetting telemetry, zone, trial, and timer states on rapid restarts.
  - Normalized \`tower_trial\` payload tokens from list to tuple \`(stage, trial)\` for consistent mapping against \`ENDLESS_TOWER_TRIALS\`.
- **Save Reader File Filtering (\`detection.save_reader\`)**:
  - Filtered non-regular candidate paths using \`stat.S_ISREG\` to eliminate stat race conditions and prevent scanning invalid directories.
- **Discord RPC & Updater Lifecycle (\`integrations.discord_rpc\`, \`core.orchestrator\`, \`integrations.updater\`)**:
  - Reset \`last_retry_time\` to 0.0 upon connection drop to permit an immediate reconnection attempt before exponential backoff.
  - Added \`join()\` to \`UpdaterProtocol\` and \`AppUpdater\` ensuring clean shutdown synchronization within the application timeout deadline.

### CI & Tooling
- **Workflow & Tooling Hardening (\`.github/workflows/release.yml\`, \`tools/\`)**:
  - Replaced ad-hoc string parsing in \`release.yml\` with Python standard library \`tomllib\` for robust dynamic version extraction.
  - Added CI verification guaranteeing architecture SVG assets match constants in \`tools/generate_diagrams.py\`.
  - Replaced direct \`sys.path\` mutations and unsafe assignment overrides with structured patch utilities in testing tools.

## [v2.3.3] - 2026-11-10

### Bug Fixes & Reliability
- **Win32 Platform Error Handling (`core.platform`)**:
  - Propagated explicit `FileNotFoundError` and `OSError` in `read_file_shared_text()` on Win32 handle creation errors, removing silent exception fallback to standard `open()`.
- **Detection Engine & Startup Lifecycle (`detection.detector`)**:
  - Fast-failed file reads on `FileNotFoundError` in `BridgeStateProvider` to avoid unnecessary retry backoff delays when bridge file is absent.
  - Preserved `is_starting` across multiple telemetry-less ticks without corrupting `last_raw_zone` or `timer_tracker.current_zone_id` with `"Starting"`.
  - Resolved canonical boss names in Endless Tower using `tower_trial` payload tokens mapped to `ENDLESS_TOWER_TRIALS`.
  - Ensured process scan timing strictly tracks monotonic clock, avoiding contamination from epoch timestamps.
- **Save Reader Dynamic Cache (`detection.save_reader`)**:
  - Cached candidate save paths while dynamically evaluating individual file `st_mtime`, detecting in-place `.sav` overwrites even when directory `st_mtime` remains unchanged.
- **Discord RPC Reconnection Backoff (`integrations.discord_rpc`)**:
  - Reset `last_retry_time` to 0.0 upon explicit `disconnect()` and `reconnect()` to permit immediate reconnect attempts without hitting failure backoff.
- **UI Tray File Descriptor Safety (`ui.tray_app`)**:
  - Wrapped icon image loading in a context manager to guarantee proper file handle cleanup on Win32.

### Architecture & Refactoring
- **Updater Protocol Decoupling (`core.orchestrator`)**:
  - Introduced `UpdaterProtocol` structural interface to decouple update checking logic from `AppOrchestrator`.
  - Enhanced `AppOrchestrator.stop()` with deterministic updater cancellation and worker thread join bounded by a monotonic shutdown deadline budget.

### CI & Tooling
- **VirusTotal Scanner Polling (`.github/scripts/virustotal_scan.py`)**:
  - Added `min_interval` property to `RateLimiter` and enforced a minimum 5.0s wait in `poll_analysis` to prevent tight polling loops.
- **Dynamic Tag Resolution (`.github/workflows/release.yml`)**:
  - Replaced hardcoded fallback release tag strings with dynamic extraction from `pyproject.toml` and `__init__.py`.

## [v2.3.2] - 2026-11-08

### Bug Fixes & Reliability
- **Discord IPC Protocol Resilience (`integrations.discord_rpc`)**:
  - Handled zero-length frame payloads gracefully in `DiscordFrameCodec.decode()`.
  - Added automated `OP_PING` heartbeat auto-reply (`OP_PONG`) and clean disconnect handling on `OP_CLOSE` during IPC message receive loops.
  - Preserved `_last_target_pid` across telemetry ticks to ensure accurate activity clearing upon disconnect.
  - Sanitized cache fingerprints with truncated `large_text` to eliminate redundant IPC dispatch.
- **Win32 Platform Primitives & Ctypes Signatures (`core.platform`)**:
  - Replaced unsafe `ctypes.windll.kernel32.GetLastError()` with module-level `_kernel32` (`ctypes.WinDLL("kernel32", use_last_error=True)`) and `ctypes.get_last_error()`.
  - Declared explicit `argtypes` and `restype` signatures for `CreateMutexW` and `PeekNamedPipe`.
  - Propagated `FileNotFoundError` explicitly in `read_file_shared_text()` for Win32 error codes `ERROR_FILE_NOT_FOUND` (2) and `ERROR_PATH_NOT_FOUND` (3).
- **System Tray Tooltip Protection (`ui.presentation`, `ui.tray_app`)**:
  - Enforced `WIN32_MAX_TRAY_TITLE_LENGTH = 127` character limit with ellipsis truncation in `format_tray_title()` to prevent Win32 shell notification icon title overflow exceptions.
  - Safely handled `None` game state in tray tooltip formatting and guarded `icon.title` assignments with exception suppression.
- **Updater Lifecycle & Thread Cancellation (`integrations.updater`)**:
  - Added `AppUpdater.cancel()` using `threading.Event` to interrupt pending background update delays and checks cleanly.
  - Guarded against concurrent background update worker threads when already in `UpdateState.CHECKING`.
- **Orchestrator Subscription Deduplication (`core.orchestrator`)**:
  - Prevented double-dispatch of `on_update_available` and duplicate registration of `on_state_change`.

### Performance & Polling
- **Save Reader mtime Caching (`detection.save_reader`)**:
  - Implemented O(1) `st_mtime` caching for save directory lookup and `.sav` globbing (`_latest_dir_cache`, `_dir_sav_cache`), avoiding repeated disk traversal during gameplay loops.

### Testing & CI
- **Continuous Integration Pipeline (`.github/workflows/release.yml`, `pyproject.toml`)**:
  - Added Prettier style validation for `game_data.json` to the release workflow.
  - Added executable smoke test (`dist/Expedition33_RPC.exe --smoke-test`) to CI build verification.
  - Extended Ruff and Pyright inclusion to `.github/scripts/**`.
- **Adversarial & Concurrency Test Suites (`tests/`)**:
  - Added comprehensive integration tests for Discord IPC edge cases (empty payloads, ping/pong, pipe errors), updater cancellation, orchestrator subscription lifecycle, and Win32 tray title bounds.

## [v2.3.1] - 2026-11-08

### Bug Fixes & Reliability
- **Discord IPC UTF-8 Truncation (`core.presence`, `ui.presentation`)**:
  - Enforced byte-safe UTF-8 truncation in `PresencePayload` layer to prevent frames from exceeding Discord IPC's 128-byte limit across multi-byte character languages.
- **Monotonic Exponential Backoff (`integrations.discord_rpc`)**:
  - Switched `DiscordRPCManager` reconnection retry timing from wall-clock time to `time.monotonic()` with exponential backoff, preventing connection flooding during Discord restart.

### Performance & Architecture
- **Lazy Loading of Game Catalog (`detection.game_data`, `detection.normalization`)**:
  - Deferred loading of `game_data.json` by converting `_MAIN_MENU_DISPLAYS` to a cached lazy helper in `normalization.py`.
  - Deferred `TARGET_PROCESS_NAMES` and `MAIN_MENU_TOKENS` catalog evaluation in `game_data.py` to maintain zero file I/O overhead on module import.
- **Cross-Platform Primitives Encapsulation (`core.platform`, `ui.tray_app`)**:
  - Encapsulated Win32 `SHBrowseForFolderW` ctypes implementation inside `core.platform.open_folder_dialog()`, eliminating raw `ctypes` usage in domain/UI layers.
- **Structured Logging (`integrations.updater`, `core.startup`)**:
  - Replaced remaining print statements with structured module-level loggers.

### Testing & Code Quality
- **Test Suite Hygiene & Deduplication (`tests/`)**:
  - Deduplicated `SettingsService` tests between `test_core_lifecycle.py` and `test_settings.py`.
  - Propagated deterministic timestamps to `GameDetector.get_game_language()` in unit tests.
  - Removed obsolete `type: ignore` comments in test harness files and marked binary assets in `.gitattributes`.

## [v2.3.0] - 2026-11-07

### New Features
- **Granular Menu Substate Resolution (`detection.normalization`, `ui.presentation`)**:
  - Introduced `resolve_menu_substate` and `MenuSubstate` detecting specific game menu stages: *Initial Screen* (Bootstrap/Logos), *Title Screen* ("Press Any Key"), *Main Menu*, *Loading Save*, *In Settings*, and *New Game*.
  - Full native localization across all 20 supported languages in Discord Rich Presence details/state and Windows system tray menus.
- **Process Startup & Loading Phase (`detection.detector`, `ui.presentation`)**:
  - Added discrete `is_starting` lifecycle tracking for process launch before the first telemetry frame arrives ("Starting... / Loading...").
  - Locked `has_received_telemetry` flag prevents false regressions to starting screens during transient telemetry delays.
- **Dynamic Checkpoint Synchronization (`detection.detector`)**:
  - Enabled sub-millisecond dynamic checkpoint synchronization via `SaveFileReader` when bridge checkpoint data is empty.
  - Automatically captures intra-zone fast travel and resting camp transitions via O(1) `st_mtime` caching without CPU polling overhead.
- **Combat Telemetry Heartbeat (`bridge.zip`)**:
  - Lua mod continuously emits heartbeat telemetry frames during combat encounters to preserve the 5.0s TTL freshness SLA across extended boss fights.
  - Added safe widget visibility introspection for settings and save menu screens.

### Bug Fixes & Hardening
- **Save Reader Checkpoint Resolution Guard (`detection.detector`)**:
  - Eliminated redundant conditional checks in checkpoint fallback branch, centralizing Endless Tower and starting state filters.
  - Deduplicated fallback state assignment between active and fallback detector branches.
- **Tray Menu Redraw Suppression (`ui.tray_app`)**:
  - Extended menu comparison cache to include `raw_zone` and `is_starting`, preventing redundant tray context menu redraws during substate transitions.

### Refactoring & Code Quality
- **Strict PEP 695 Typing (`detection.normalization`)**:
  - Strongly typed `resolve_menu_substate` with `MenuSubstate` return type alias, exported in `__all__` under zero Pyright warnings.
  - Cleaned unreferenced temporary variables in string normalizer routines.
- **Test Suite Expansion (`tests.detection.test_detector`, `tests.ui.test_presentation_and_ui`)**:
  - Added unit test coverage for initial startup telemetry delays, fast-travel save reader updates, and localized menu substate presentation across Italian and English.

### Documentation & Architecture
- **Interactive SVG Architecture Diagrams (`docs/`, `tools.generate_diagrams`)**:
  - Updated pipeline and state machine diagrams illustrating dynamic checkpoint synchronization and fallback exploration.
- **Agent & Developer Directives (`AGENTS.md`, `ARCHITECTURE.md`)**:
  - Codified runtime invariants for startup telemetry lifecycle, heartbeat SLAs, and save reader checkpoint fallbacks.

## [v2.2.0] - 2026-11-07

### New Features & Test Harness
- **Fluent Game Session Simulator (`tests.harness.game_session`)**:
  - Introduced `GameSessionSimulator` context manager providing high-level deterministic game session simulation with telemetry, process scanning, and combat transitions.
  - Built-in multi-stage storyboard scenarios (`boss_fight`, `tower_climb`, `rare_boss`, `multi_enemy`) for reproducible dry-run integration testing.
- **Discord Wire Protocol & Adversarial Testing Suite (`tests.integrations.test_adversarial_discord`, `tests.harness.discord_pipe`)**:
  - Implemented comprehensive 620+ line adversarial test suite validating `<II` binary wire framing, little-endian struct packing, opcode bounds (`VALID_OPCODES`), Discord 128-byte string field truncation, and connection flapping resilience.
  - Added binary header layout validation directly into `DiscordPipeSimulator`.
- **Telemetry Storyboard Tooling (`tools.simulate_telemetry`)**:
  - Added `--list-scenarios` CLI flag to inspect all registered playback scenarios, step counts, and duration estimates.
  - Decoupled scenario definitions directly to the test harness SSOT.
- **Calibrated 1:1 Discord Activity Preview Generator (`tools.generate_discord_preview`, `docs/`)**:
  - Added preview generator script utilizing genuine Discord `gg sans` typography and official dark-theme (#1e1f22) styling.
  - Optimized animated GIFs in `docs/github/`, reducing asset weight by >80% while enhancing visual fidelity.

### Performance & Engine Hardening
- **Throttled Language Resolution (`detection.detector`)**:
  - Implemented 5.0-second interval throttling on `GameUserSettings.ini` language discovery, eliminating disk I/O and mtime inspections during continuous active detection.
- **O(1) Main Menu Detection (`detection.normalization`)**:
  - Converted title and menu string lookups across all 20 localization catalogs into a precomputed `frozenset` (`_MAIN_MENU_DISPLAYS`), eliminating iterative table scans.
- **Orchestrator Lifecycle & Memory Streamlining (`core.orchestrator`)**:
  - Eliminated redundant tracking attributes (`_started`, `_is_installing_bridge`, `_last_detected_pid`, `_last_detected_create_time`), deriving process transitions directly from atomic `GameState` snapshots.
  - Enforced structured logging (`logger.error`, `logger.info`) across bridge installation and subscriber error handlers.

### Refactoring & Code Cleanup
- **Dead Code Purge (`core.orchestrator`, `detection.detector`)**:
  - Removed deprecated `bridge_auto_installed` property and empty updater event handlers.
  - Cleaned up unreferenced `last_zone` attributes and redundant `SaveFileReader` re-export from `detector.py`.
- **Direct Test Double Conformance (`tests.harness.game_session`, `tests.harness.test_fake_process`)**:
  - Decoupled `MagicMock` in favor of direct `FakeProcess` protocol implementation.
  - Refactored `test_fake_process.py` to focus on observable interface contracts.

### Documentation
- **Architecture Blueprints & Agent Directives (`ARCHITECTURE.md`, `AGENTS.md`, `README.md`)**:
  - Deepened architecture documentation covering the 5-minute mental model, data pipeline, and dry-run test harness design.
  - Formulated imperative developer and AI agent directives with strict quality gate rules.

## [v2.1.0] - 2026-11-07

### New Features
- **Storyboard Telemetry Simulator (`tools.simulate_telemetry`)**:
  - Added `--scenario` and `--speed` command-line flags for timed multi-stage telemetry playback.
  - Built-in scenarios include `boss_fight` (exploration, combat against Duollistes, and victory transition) and `tower_climb` (climbing consecutive Endless Tower trials).

### Bug Fixes
- **Resilient IPC Shared Text Chunking & UTF-8 Protection (`core.platform`, `detection.detector`)**:
  - Hardened Win32 `read_file_shared_text` to read files completely via 64KB chunking before decoding UTF-8, preventing multi-byte sequence corruption straddling buffer boundaries.
  - Handled `UnicodeDecodeError` cleanly during concurrent half-written IPC reads.
- **Save Reader Dormancy Enforcement (`detection.detector`, `tools.verify_save_reader_dormancy`)**:
  - Strictly restricted save reader binary parsing to when bridge telemetry is inactive or stale, ensuring zero disk overhead during normal bridge operation.
- **Orchestrator Shutdown Deadline (`core.orchestrator`)**:
  - Implemented cumulative monotonic deadline (3.0s total) across worker and bridge install thread join calls to prevent shutdown hangs.

### Refactoring & Performance
- **Save Reader Token Matching & Mtime Discovery (`detection.save_reader`)**:
  - Pre-compiled regex patterns for level assets and spawn points.
  - Converted semantic zone aliases and token comparisons to set/frozenset lookups.
  - Streamlined latest `.sav` file discovery using `max()` with error-resilient file modification timestamps.
- **GUI Dependency Decoupling (`core.smoke`, `build_exe`)**:
  - Decoupled `tkinter` from smoke test suite and excluded `tkinter`/`_tkinter` modules in PyInstaller build configuration for leaner executables.

### Documentation & Architecture
- **Interactive Architecture & Telemetry Pipeline Diagrams (`ARCHITECTURE.md`, `README.md`, `docs/`)**:
  - Published comprehensive architectural specification covering zero game footprint, tiered fallbacks, and threading models.
  - Added interactive SVG data pipeline and threading diagrams embedded in documentation and validated by CI tests.

## [v2.0.8] - 2026-11-02

### Architecture & Platform Hardening
- **Non-Blocking Pipe Polling (`core.platform`, `integrations.discord_rpc`)**:
  - Centralized Win32 named pipe readiness inspection (`PeekNamedPipe`) into a reusable, cross-platform functional primitive (`peek_named_pipe_ready`).
  - Completely decoupled low-level ctypes and msvcrt calls from the Discord IPC transport loop, enabling seamless mocking and immediate pass-through in non-Windows environments.
- **Save Reader Protocol Decoupling (`detection.detector`, `detection.save_reader`)**:
  - Introduced `SaveReaderProtocol` to formalize the boundary between game telemetry detection and save file parsing.
  - Enabled pure dependency injection in `GameDetector`, allowing unit tests to exercise detector states without spawning filesystem watchers or save parsers.
- **De-bloated Bridge Installer Directory Resolution (`integrations.bridge_installer`)**:
  - Eliminated slow, exhaustive disk partition scans (`psutil.disk_partitions()`) and redundant drive search loops.
  - Streamlined candidate directory discovery directly through known Steam library manifests and registry entries, cutting startup latency and preventing disk spin-ups.

### Quality Assurance & SSOT Tooling
- **Static Catalog & Endless Tower Validator (`tools/verify_game_data.py`, `tests/ci`)**:
  - Created an autonomous SSOT validator ensuring 100% presentation key symmetry across all 20 supported languages and validating the strict schema of all 33 Endless Tower stages.
  - Integrated static catalog validation directly into the CI test suite.
- **Unified Test Harness (`tests/harness`)**:
  - Introduced `FakeProcess` test double implementing both `ProcessLike` and `subprocess.Popen` protocols with line-buffered stream simulation.
  - Extracted standardized `create_telemetry_payload` factory shared across simulation tools and session harnesses.
  - Re-architected process lifecycle tests (`tests/e2e/test_process_lifecycle.py`) to execute deterministically across any host operating system without `@pytest.mark.skipif`.
- **Wire Protocol UTF-8 Boundary Tests (`tests/ui`)**:
  - Consolidated UI test suites into `test_presentation_and_ui.py`.
  - Added strict boundary assertions verifying that 128-byte Discord field truncations never slice multi-byte UTF-8 sequences (3-byte Chinese, 2-byte Cyrillic, 4-byte emojis).

## [v2.0.7] - 2026-10-19

### Fixed & Hardened
- **Catalog Key Symmetry & Translation Restoration (`assets/game_data.json`, `tests/detection/test_game_data.py`)**:
  - Restored 90 missing localized checkpoint alias keys across all 19 non-Italian catalogs, guaranteeing 100% key symmetry and allowing foreign clients to cleanly resolve Italian in-game flags to their localized equivalents.
  - Eliminated special-case language exclusions in test assertions (`if lang != "it":`), enforcing strict bidirectional catalog symmetry.
- **Cross-Platform Bridge Discovery (`integrations.bridge_installer`)**:
  - Fixed path separator handling on non-Windows environments using `pathlib.Path` joins, preventing malformed paths with literal backslashes.
  - Added Linux and Steam Deck standard Steam library discovery roots (`~/.local/share/Steam`, `~/.steam/steam`, `~/.var/app/...`).
- **COM STA Initialization for Directory Picker (`ui.tray_app`)**:
  - Wrapped `SHBrowseForFolderW` with `OleInitialize` and `OleUninitialize` in `_prompt_folder_selection`, preventing COM initialization failures with `BIF_NEWDIALOGSTYLE`.
- **Standalone Execution Bootstrapping (`main.py`)**:
  - Restored `src` directory insertion into `sys.path` in `main.py`, enabling direct execution without prior virtualenv editable package installation.
- **Save Games Path Test Coverage (`tests/detection/test_compat_paths.py`)**:
  - Added full test coverage for `get_save_games_paths` across Windows, Proton, Wine, and custom overrides.

## [v2.0.6] - 2026-10-19

### Added
- **Cross-Platform Save Directory Resolution (`detection.compat_paths`, `detection.save_reader`)**:
  - Implemented `get_save_games_paths()` and `resolve_user_data_path()` supporting Proton, Wine, SteamOS, and Linux compat paths (`STEAM_COMPAT_DATA_PATH`, `WINEPREFIX`, and standard Steam library roots).
  - Integrated dynamic user data path resolution into `SaveFileReader` for robust multi-environment save parsing.
- **Dynamic Process & Main Menu Catalog Access (`detection.game_data`)**:
  - Added `get_target_process_names()` and `get_main_menu_tokens()` dynamically reading custom overrides from `game_data.json` with safe built-in fallbacks.

### Fixed & Hardened
- **Safe Bridge Extraction & Path Normalization (`integrations.bridge_installer`)**:
  - Added zip-slip directory traversal guards (`is_relative_to`) during Lua bridge archive decompression.
  - Switched file extraction to memory-safe `shutil.copyfileobj` streaming and fixed drive-root path formatting across candidate search directories.
  - Enhanced error diagnostics with explicit permission feedback if the game process is locking files.
- **Memory-Mapped Save Point Inspection (`detection.save_reader`)**:
  - Migrated `EXPEDITION_*.sav` parsing to read-only memory-mapping (`mmap.mmap`), eliminating complete file loading into memory while searching for `LastUsedSavePoint`.
  - Added defensive guards against zero-byte corrupted save files.
- **Accurate Tower Trial Matcher (`detection.normalization`, `detection.detector`)**:
  - Replaced substring matching with set-based alphanumeric token comparison in `resolve_tower_trial`, eliminating false positive collisions between normal enemies and trial bosses.
  - Refined Endless Tower detection in `GameDetector` to ignore false hits on zones such as "workshop".
- **Discord Presence Fingerprint Completeness (`integrations.discord_rpc`)**:
  - Extended presence cache fingerprint to track `large_text`, `small_image`, `small_text`, `party_id`, and `party_size`, ensuring presence updates immediately when secondary metadata changes.
- **Native Win32 Directory Picker (`ui.tray_app`)**:
  - Replaced Tkinter file dialog with native Win32 `SHBrowseForFolderW` dialog via `ctypes`, eliminating GUI freezes and window management overhead.
- **Thread-Safe Settings Persistence (`core.settings`)**:
  - Protected `SettingsService` state modifications with reentrant lock (`threading.RLock`) and isolated temporary file writing using process and thread identifiers.
- **Win32 Shared File Reading (`core.platform`)**:
  - Ensured reliable OS file descriptor closure via `closefd=True` during shared text reading.

### Changed & Optimized
- **Catalog Normalization & Size Optimization (`assets/game_data.json`)**:
  - Deduplicated punctuation and whitespace variations across all 20 language catalogs, slashing file size by ~40% (~18,500 lines cleaned) without loss of semantic coverage.
- **Optimized VirusTotal Upload Streaming (`.github/scripts/virustotal_scan.py`)**:
  - Optimized multipart payload assembly via preallocated `bytearray` and `memoryview` slice reads.
  - Standardized JSON report format with structured file verification stats and generated timestamps.
- **Test Suite Expansion & CI Speedup**:
  - Added unit test suites for VirusTotal scan reporting, save reader mmap/empty file handling, bridge installer zip-slip protection, detector tower edge cases, and normalization token matching.
  - Separated fast unit tests fail-fast from integration tests in GitHub Actions CI.

## [v2.0.5] - 2026-10-18

### Fixed
- **Discord Wire Protocol 128 UTF-8 Bytes Boundary Clamping (`ui.presentation`)**:
  - Fixed `truncate_presence_field` to strictly clamp at the 128 **byte** UTF-8 wire protocol limit instead of character count.
  - Implemented safe byte-boundary decoding with `errors="ignore"`, preventing packet rejections and IPC socket crashes when displaying multibyte languages (Chinese, Russian, Japanese, Korean, Arabic, emojis).
  - Added dedicated test coverage in `tests/ui/test_presentation.py`.

### Changed & Optimized
- **Non-blocking Asynchronous Lua Bridge Auto-Installation (`core.orchestrator`)**:
  - Offloaded `bridge.zip` unzipping and filesystem modifications to a background daemon thread with guard flags and a 30s cooldown.
  - Eliminated telemetry polling loop jitter (0.5–2s freeze) and Discord socket heartbeat timeouts on game launch.
- **Clean Event Subscription Pattern (`core.orchestrator`, `ui.tray_app`)**:
  - Replaced runtime monkey-patching of `orchestrator.on_update_available` with formal `subscribe_update_available()` observer pattern returning an idempotent unsubscribe callback.
- **Simplified Settings Persistence Architecture (`core.settings`)**:
  - Replaced complex locking and nanosecond temp files with a streamlined typed `Settings` dataclass and atomic `.replace()` operations, with in-memory rollback on filesystem errors.

## [v2.0.4] - 2026-10-18

### Added
- **Persistent Checkpoint Save Reader Fallback (`detection.save_reader`)**:
  - Restored and modernized `SaveFileReader` (Python 3.12+, zero external dependencies) to dynamically read the active player save (`EXPEDITION_*.sav`).
  - Extracts `LastUsedSavePoint` and validates semantic zone matching, restoring checkpoint presence display in parentheses (e.g. `Verso's Drafts (Candy Land)`) even when the in-game save menu is closed.
  - Implemented cached binary inspection with filesystem `mtime` checking for zero overhead.

### Fixed
- **Eliminated Engine Game Thread Freezes & Micro-Stutters**:
  - Fixed severe periodic stutter (0.5–1.0s every 4 seconds) caused by UE4SS Lua bridge debug routines iterating `FindAllOf("UserWidget")` across 100,000+ UObjects and all streaming levels on the engine Game Thread.
  - Streamlined `main.lua` to O(1) level identification via `UGameplayStatics::GetCurrentLevelName()`, eliminating all level iteration and blocking disk I/O.
  - Updated bundled `src/expedition33_rpc/assets/bridge.zip`.

## [v2.0.3] - 2026-10-14

### Fixed
- **Settings Persistence Optimization & Responsiveness**:
  - Implemented thread-safe in-memory caching and reentrant locking (`RLock`) in `SettingsService`, eliminating redundant disk reads during setting queries and toggles.
  - Adopted direct binary stream write with EAFP parent directory recreation, cutting hot-path UI toggle latency from ~12.6ms down to ~0.26ms.
  - Hardened multi-process temporary filename generation with `os.getpid()`, unique thread IDs, and high-precision timestamps to prevent collisions.
  - Added filesystem modification timestamp (`st_mtime`) tracking to automatically detect and merge external configuration file changes.
  - Suppressed debug standard output in tray menu actions to avoid terminal I/O latency regressions in headless test runners.

## [v2.0.2] - 2026-10-14

### Changed
- **Optimized Lazy Telemetry Catalog Loading**:
  - Guarded `game_data.__getattr__` with strict `_LAZY_ATTRIBUTES` whitelist before reading JSON catalogs, preventing premature 1.26MB file reads during Python module inspection.
  - Eliminated top-level catalog imports from `normalization.py` and `presentation.py` in favor of deferred module-attribute access.
- **Franciscan Architectural Refactoring & Pruning**:
  - Extracted smoke test logic from `core/app.py` into dedicated `core/smoke.py` and registered PyInstaller hidden import.
  - Pruned unused ghost hash maps, redundant sentinels (`_UnsetType`), duplicate parameters, and unused platform lock wrappers.
  - Streamlined `AppOrchestrator` state change subscriber dispatching to ensure decoupled and concurrent multi-listener delivery.

### Fixed
- **Process Lifecycle & Steam AppID Compatibility**:
  - Decoupled process lifecycle validation from strict AppID dependency, preventing false disconnects on alternative distribution paths.
  - Hardened bridge provider injection in `GameDetector` to allow deterministic opt-out via `bridge_provider=None` using sentinel defaults.

## [v2.0.1] - 2026-10-14

### Fixed
- **Folder Selection Dialog Lifecycle & Process Isolation**:
  - Isolated folder selection (`_prompt_folder_selection`) into a dedicated worker thread with its own clean Single-Threaded Apartment (STA) and Win32 message pump, eliminating deadlocks with `pystray`'s system tray window message loop.
  - Bound native directory dialogs explicitly to the Tk root window (`parent=root`), ensuring proper window ownership hierarchy under Windows DWM.
  - Implemented guaranteed cleanup in `finally:` blocks with `root.attributes("-topmost", False)`, `root.update_idletasks()`, `root.update()`, and `root.destroy()`, ensuring the dialog window closes and disappears immediately upon clicking Cancel or the window close (`X`) button without leaving frozen ghost windows.
  - Added comprehensive lifecycle and cancellation unit tests for folder selection.

## [v2.0.0] - 2026-10-14

### Added
- **Decoupled Presence Engine (`core.presence`)**:
  - Introduced immutable `PresencePayload` Data Transfer Object (DTO) encapsulating all Discord rich presence state fields (`state`, `details`, `large_image`, `large_text`, `small_image`, `small_text`, `start_timestamp`, `pid`).
  - Completely decoupled `DiscordRPCManager` from the UI layer (`ExpeditionTrayApp`) and domain models: the presence client exclusively consumes `PresencePayload`, enabling pure headless operation and isolated unit testing.
- **Native Platform Abstraction Layer (`core.platform`)**:
  - Consolidated all operating system interactions into a unified platform module (`core.platform`):
    - `PlatformMutex`: Named Win32 Mutex on Windows with automatic POSIX advisory file lock (`fcntl.flock`) fallback on Linux/macOS.
    - `FileLock`: Robust cross-platform non-blocking file locking for atomic configuration updates.
    - `PlatformRegistry`: Safe abstraction over Windows Registry (`winreg`) with no-op fallbacks for POSIX platforms.
  - Completely eliminated direct low-level Win32 ctypes and winreg imports from application business logic.
- **Interactive Telemetry Simulation Harness (`tools/simulate_telemetry.py`)**:
  - Added standalone developer CLI tool for simulating game lifecycles, combat transitions, Endless Tower trials, and location changes in real-time or automated batch mode.
  - Added automated simulation regression tests (`tests/detection/test_simulate_telemetry.py` and `tests/e2e/test_process_lifecycle.py`), expanding test suite to 175 automated tests.

### Changed
- **Zero Static Type Suppressions & 100% Pyright Strict Safety**:
  - Eradicated all 12 static type suppressions (`type: ignore`) across production and test code.
  - Full codebase strict type compliance validated under Python 3.12+ and Pyright with 0 errors and 0 warnings.
- **Detection Kernel Purification & LRU Caching**:
  - Standardized domain combat and exploration states around canonical `Exploring` domain tokens.
  - Replaced complex lazy data structures with standard Python `functools.lru_cache` and direct protocol bindings (`BridgeProviderProtocol`).
  - Implemented adaptive idle polling in detector to minimize background CPU usage when the game is not running.
- **Package Entrypoint Lazy Exports**:
  - Modernized `src/expedition33_rpc/__init__.py` with PEP 562 module-level `__getattr__` and `__dir__`, ensuring fast startup times by deferring heavyweight imports until accessed.

## [v1.9.0] - 2026-10-13

### Added
- **Universal 20-Language Localization**:
  - Extracted and normalized official in-game strings across all 20 officially supported languages directly from Unreal Engine `.locres` binary catalogs: English (`en`), Italian (`it`), French (`fr`), German (`de`), Spanish (`es`), Latin American Spanish (`es-419`), Japanese (`ja`), Korean (`ko`), Polish (`pl`), Brazilian Portuguese (`pt-BR`), Russian (`ru`), Simplified Chinese (`zh-Hans`), Traditional Chinese (`zh-Hant`), and more.
  - Guaranteed 100% key symmetry across all 765 checkpoint tags and 48 exploration zones in all 20 languages.
  - Fully mapped all 33 Endless Tower stages and trials from game data table `ST_BattleTowerStages` with localized stage and trial titles across all languages.
  - Localized Discord Rich Presence details and state presentation templates across all 20 languages.
- **SSOT Asset Catalog Architecture & Code Style Standards**:
  - Consolidated presentation templates, localized strings, and domain dictionaries into `src/expedition33_rpc/assets/game_data.json` as the Single Source of Truth (SSOT).
  - Integrated Prettier formatting (`.prettierrc.json`, `.prettierignore`) and added automated Prettier validation in GitHub Actions CI.
- **Concurrency & IPC Hardening (`FILE_SHARE_DELETE`)**:
  - Enforced Win32 `FILE_SHARE_DELETE` sharing flags on Windows file handles when reading bridge telemetry files, eliminating race condition locks during concurrent file writes by the game's Lua thread.
- **Lua Bridge Integrity & Syntax Validation**:
  - Embedded updated authentic UI token names inside the bundled `bridge.zip` asset.
  - Added automated Lua tokenizer and AST syntax validator harness (`tests/harness/lua_validator.py`) to prevent bridge script regressions during build time.

### Changed
- **Dependency Injection & Callback Modernization**:
  - Completed explicit Protocol-based Dependency Injection across `AppOrchestrator`, `GameDetector`, and UI layers.
  - Streamlined orchestrator communication from generic multi-consumer pub/sub buses to direct, typed 1-to-1 event callbacks.
  - Expanded automated test suite to 148 unit, integration, and E2E tests.

## [v1.8.0] - 2026-10-12

### Added
- **Multi-Target Process Unification (Steam & Game Pass WinGDK)**:
  - Added seamless simultaneous detection support for both Steam (`SandFall-Win64-Shipping.exe`) and PC Game Pass / Microsoft Store (`SandFall-WinGDK-Shipping.exe`) game editions.
  - Unified detection target configuration to `target_process_names` with dynamic process image resolution.
- **Immutable Process Context (`GameProcessInfo`)**:
  - Encapsulated PID, executable name, and resolved binary paths within immutable `GameProcessInfo` and `GameState` domain structures.
  - Bound Discord Rich Presence directly to the detected executable PID for both Steam and WinGDK targets, guaranteeing accurate Discord activity association.
- **Discord IPC Protocol Framing (`DiscordFrameCodec`)**:
  - Extracted binary length-prefix framing and JSON payload encoding into dedicated, unit-tested `DiscordFrameCodec`, eliminating nested wrapper abstractions.
- **Structural Protocol Typing**:
  - Introduced clean `typing.Protocol` definitions for `ProcessLike`, `BridgeInstallerProtocol`, and `StartupProtocol`.
- **Precompiled Hash Lookup Acceleration**:
  - Optimized checkpoint tag lookups using precompiled $O(1)$ dictionary lookups instead of repetitive regular expression scans.

### Changed
- **Ultra-Fast Test Suite Execution**:
  - Accelerated full test suite runtimes to under 2.2 seconds by replacing wall-clock sleep loops with deterministic iterations, lowering test HTTP server polling intervals to 0.01s, and injecting virtual `time_provider` clocks into telemetry providers.
- **Facade Encapsulation in AppOrchestrator**:
  - Replaced ceremonial wrapper services with clean atomic facade methods (`install_bridge_to`, `subscribe_update_available`).
  - Added thread-safe state synchronization and re-entrant update subscription handling.

### Fixed
- **PyInstaller Bundled UI Smoke Test in CI**:
  - Hardened GitHub Actions release workflow with automated headless smoke testing of PyInstaller executable binaries, ensuring correct bundling of Tkinter, PIL, pystray, and platform dependencies.

## [v1.7.0] - 2026-10-11

### Added
- **Headless Application Orchestrator (`core.orchestrator`)**:
  - Introduced `AppOrchestrator` central coordinator to decouple lifecycle management, state polling, and external service interactions from GUI event loops.
  - Added thread-safe pub/sub notification mechanisms and lifecycle synchronization (`start()`, `stop()`, `tick()`).
  - Added exponential backoff retry mechanism for automatic UE4SS bridge deployment upon detection failures.
- **Pure Presentation Formatting Layer (`ui.presentation`)**:
  - Extracted string formatting, combat details, and presence string assembly into pure, stateless functions (`format_discord_presence`, `format_location_name`, `format_tray_status`), preventing divergent UI/Discord text and allowing 100% test coverage without UI mocks.
- **Pure Domain String Normalization (`detection.normalization`)**:
  - Isolated clean string sanitization, token stripping, and checkpoint parsing from low-level I/O.
- **Cross-Platform Compatibility Paths (`detection.compat_paths`)**:
  - Added Linux and Steam Deck Proton/Wine prefix resolution alongside native Windows paths, ensuring smooth telemetry file discovery across varied operating environments.
- **Comprehensive Mirrored Test Suite & Test Harness**:
  - Re-architected test suite to mirror `src/` modular layout across `tests/core/`, `tests/detection/`, `tests/integrations/`, `tests/ui/`, `tests/e2e/`, and `tests/harness/`.
  - Added mock Discord IPC pipe transport, in-process HTTP updater test server, and multi-threaded IPC concurrency stress tests, reaching 114 automated tests.
  - Added GitHub Actions CI workflow (`.github/workflows/ci.yml`) validating multi-platform test passes, linting, formatting, and type checks.

### Changed
- **Pure Real-Time Telemetry Pipeline**:
  - Bound `GameDetector` directly to `BridgeStateProvider` consuming telemetry from the UE4SS Lua bridge with an enforced 5.0-second freshness window.
  - Eliminated stale combat states and lingering zone information through strict timestamp validation.
- **Native Lightweight Discord IPC Client (`integrations.discord_rpc`)**:
  - Replaced external third-party client wrappers with an in-house asynchronous wire client featuring automatic rate-limiting, thread-safe cache invalidation (`invalidate()`), and resilient reconnection logic.
- **Atomic Configuration Management (`core.settings`)**:
  - Migrated configuration persistence from the Windows Registry to thread-safe, atomic JSON storage (`%APPDATA%/Expedition33_RPC/settings.json`) with automatic backward-compatible migration of legacy registry keys.
- **Centralized Asset Catalog (`assets/game_data.json`)**:
  - Externalized static game data dictionaries, trial mappings, and regex definitions into a standalone JSON asset catalog loaded lazily.

### Removed
- **Legacy Binary Save File Parsing**:
  - Completely purged `detection.save_reader`, save-file binary decoders, and associated static test fixtures, reducing binary footprint and eliminating disk I/O contention with the game engine.

## [v1.6.0] - 2026-10-06

### Changed
- **Python 3.12 Runtime & Toolchain Modernization**:
  - Upgraded target Python version requirement to `>=3.12` (`.python-version` pinned to `3.12`, Pyright and Ruff configured for `py312`).
  - Adopted PEP 695 native type parameter and type alias syntax (`type TowerTrial = tuple[int, int] | str`, `type RawGameData = dict[str, Any]`, `type UpdateCallback`, `type ExitCallback`).
  - Adopted PEP 698 `@override` decorator in polymorphic telemetry providers (`BridgeStateProvider`, `SaveFileStateProvider`).
  - Modernized `updater.py`, `discord_rpc.py`, and `tray_app.py` with Python 3.12 structural pattern matching (`match/case`) for game trials, combat encounters, and updater states.
  - Replaced manual chunked loops and full-binary memory reads with Python 3.12 native streaming `hashlib.file_digest` in `scripts/virustotal_scan.py` and GitHub Actions release workflow.
  - Normalized package versioning in `pyproject.toml` to PEP 440 (`1.6.0`).
  - Extended Pyright static type checking coverage across `src/`, `scripts/`, `tests/`, `main.py`, and `build_exe.py` with zero errors.

### Fixed
- **Cross-Platform Test Execution & Windows Registry Fallbacks**:
  - Implemented graceful `ImportError` fallbacks for `winreg` across `core.settings`, `core.startup`, and `integrations.bridge_installer`, enabling the test suite (`unittest discover tests`) to run deterministically on non-Windows platforms (macOS/Linux) and CI environments without failing on missing Win32 APIs.
  - Corrected Windows autostart path resolution in `core.startup` to accurately target root `main.py` via 4-level directory traversal (`Path(__file__).resolve().parents[3] / "main.py"`).
  - Added platform guard in `core.app` single-instance check to prevent `ctypes.windll` errors on non-Windows hosts.
  - Hardened save directory discovery in `detection.save_reader` (`get_latest_save_dir`) with $O(N)$ `Path.iterdir()` and per-item `OSError` resilience during concurrent folder changes.

### Refactored
- **Asset Resolution Centralization**:
  - Extracted shared PyInstaller and development resource locator `get_resource_path()` into dedicated module `core.resources`, eliminating code duplication between `bridge_installer.py` and `tray_app.py`.
- **String Handling Modernization**:
  - Replaced legacy string replacement logic with `str.removeprefix()` in `detection.game_data` and `detection.save_reader`.

### Added
- **Modernization & Cross-Platform Test Suite (`tests/test_modernization.py`)**:
  - Added 13 comprehensive unit tests validating resource resolution, save reader resilience, Windows Registry simulation, bridge lifecycle, Discord RPC trial formatting, and VirusTotal stdout safety, expanding test coverage to 25 automated tests.
  - Added pre-build automated test verification step (`uv run python -m unittest discover tests`) to GitHub Actions release workflow.

## [v1.5.6] - 2026-09-29

### Changed
- **High-Performance VirusTotal CI Scanning Pipeline**:
  - Replaced legacy blocking `ghaction-virustotal` action with a lightweight, native Python scanner ([`scripts/virustotal_scan.py`](scripts/virustotal_scan.py)) with zero external dependencies.
  - Added deterministic SHA-256 cache verification via `GET /api/v3/files/{sha256}` to eliminate redundant uploads of unchanged assets (such as `bridge.zip`).
  - Added non-blocking direct release publishing with permanent VirusTotal permalinks, cutting CI release workflow execution time from minutes down to seconds.
  - Implemented strict rate-limiting compliance (4 req/min) with automatic backoff and retry on HTTP 429 (`Retry-After`).
  - Added automated large-file upload endpoint negotiation for binaries exceeding 32 MB.
  - Embedded real-time detection ratio metrics directly into GitHub Release notes and workflow summaries (`dist/virustotal_report.json`).
- **VirusTotal Transparency & Documentation Layout**:
  - Updated live VirusTotal audit permalinks and cryptographic SHA-256 hashes in `README.md` for `Expedition33_RPC.exe` (65/71 clean; transparent technical breakdown of all 6 heuristic/cloud ML flags: Microsoft `Wacatac.B!ml`, SentinelOne `Static AI - Suspicious PE`, Elastic `Malicious (high Confidence)`, Bkav Pro `W32.Malware.15AC2E30`, SecureAge `Malicious`, and Arctic Wolf `Unsafe`) and `bridge.zip` (63/64 clean).
  - Re-architected the Live VirusTotal Analysis Reports table with a responsive layout and compact hash previews, eliminating horizontal table overflow across standard screen widths.
  - Added an expandable `<details>` section providing one-click copyable full SHA-256 checksums matching `dist/SHA256SUMS.txt`.

## [v1.5.5] - 2026-09-29

### Fixed
- **Silent Auto-Updater Process Isolation & PyInstaller Environment Sanitization**:
  - Eliminated `Failed to load Python DLL (_MEI... python310.dll / LoadLibrary: Impossibile trovare il modulo specificato)` error on updater handover.
  - Recursively purges all PyInstaller bootloader variables (`_MEIPASS2`, `_MEIPASS`, `_PYI_PARENT_PROCESS_LEVEL`, `_PYI_ARCHIVE_FILE`, `_PYI_*`), Python environment overrides (`PYTHONPATH`, `PYTHONHOME`, `PYTHONEXECUTABLE`), and deleted `_MEI` temp directories from `PATH` in both Python and the PowerShell trampoline.
  - Switched trampoline process relaunch to direct process creation with a fully sanitized environment block (`UseShellExecute = $false`), preventing the freshly updated executable from mistaking itself for a child worker process of the terminated instance.
  - Enhanced process tree termination in updater trampoline to gracefully terminate any processes locking the target binary before applying the update.

## [v1.5.4] - 2026-09-29

### Fixed
- **Comprehensive Expedition Flag Alignment (57 Checkpoints across EN and IT)**:
  - Corrected official checkpoint and expedition flag names across 25 zones in both English and Italian.
  - Aligned names for Ancient Sanctuary (`RedForest` -> Entrance, `GiantBellAlley` -> Sanctuary Maze, `Arena` -> Giant Bell Alley), Esquie's Nest (`GestralEntry` -> Entrance, `Francois` -> Francois' Cave), Forgotten Battlefield, Frozen Hearts, Lumiere Act 3, Old Lumiere, Visages, Inside the Monolith, and single-entrance caverns.
  - Implemented zone-contextual resolution in `format_checkpoint_tag` preventing generic suffixes (e.g. `Arena`, `Plazza`, `Inside`, `Lake`, `Cave`) from colliding across maps.
- **Esquie's Nest & Francois' Cave Detection Bug**:
  - Resolved `LevelMain_EsquieNest` asset name regex mismatch in binary save reader that previously yielded `None` for level asset names.
  - Fixed detector gate `if cp_level and cp_tag:` so valid checkpoint tags are preserved even when map asset regex is non-standard.
  - Added semantic alias links in `SaveFileReader.is_checkpoint_for_zone` for `esquie`, `francois`, `yellowforest`, `chromazone`, `reacher`, `seacliff`, and `goblu`.
- **UE4SS Lua Bridge Mod Reflection Scanning**:
  - Added recursive `PropertyLink` reflection scan to `WBP_SavePointMenu_C` in `scripts/main.lua` to dynamically resolve save point subzone and checkpoint names directly from widget state.
  - Updated distribution bundle `bridge.zip` and synchronized active game installation scripts.
- **Automatic Bridge Checkpoint Normalization**:
  - Ensured all checkpoint telemetry emitted from the bridge mod is passed through `format_checkpoint_tag` for consistent localization and title cleanup.

## [v1.5.3] - 2026-09-29

### Fixed
- **Main Menu & Startup Telemetry Detection**:
  - Added native recognition for Unreal Engine startup bootstrap and main menu states (`Map_Game_Bootstrap`, `Bootstrap`, `MainMenu`, `Frontend`).
  - Emits dedicated Presence status ("Nel menu principale - Schermata dei titoli" / "In Main Menu - Title Screen") when the game launches, eliminating premature fallbacks to previous session save files on disk.
  - Implemented startup freshness validation preventing pre-launch save file fallback while the game is booting up.
  - Cleans up internal detector zone memory (`last_zone`, `last_raw_zone`) on game termination to avoid persisting previous session locations.
- **Continent Checkpoint Isolation & Map Transition Cleanup**:
  - Enforced strict checkpoint clearing whenever traveling to The Continent or transitioning between zones.
  - Eliminated orphaned checkpoint display on the overworld map (previously appending flags from departed dungeons such as `The Continent (Reverie Path)`).
  - Added on-screen widget visibility checks to the Lua bridge mod (`WBP_SavePointMenu_C:IsVisible()`) to prevent hidden/closed menu widgets from persisting checkpoint text.
  - Removed worldmap spawnpoint alias rules in the binary save reader that previously matched overworld maps.

## [v1.5.2] - 2026-09-29

### Fixed
- **Dynamic Windows Startup Path Synchronization**:
  - Automatically synchronizes and updates the Windows registry autostart entry (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`) to the active executable path whenever the app launches.
  - Resolves startup failures caused by moving the executable (e.g. from `Downloads` to `Desktop`) or stale registry paths.
  - Added existence verification in `is_startup_enabled()` to avoid showing active startup state when the registered binary path has been moved or deleted.
- **Cross-Filesystem Package Installation in uv**:
  - Configured `[tool.uv] link-mode = "copy"` in `pyproject.toml` to eliminate NTFS cross-device hardlink warnings when cache and project repositories reside on different drives (`C:` vs `D:`).

## [v1.5.1] - 2026-09-29

### Fixed
- **In-Game "Alpha" Naming Alignment for Chromatic Variant Enemies**:
  - Replaced all legacy and wiki references to "Chromatic" enemies with their official in-game designation ("Alpha"), including Endless Tower trial definitions and Super Boss encounters (e.g. *Alpha Lampmaster*, *Alpha Moissonneuse*, *Alpha Sakapatate*, *Alpha Chapelier*).
  - Corrected legacy wiki typo `Chromatic Chalier` to `Alpha Chapelier`.
  - Added autonomous normalization helper `format_enemy_name` to handle both English and Italian variants (`Chromatic`, `Cromatico/a/i/e` -> `Alpha`), ensuring compatibility with all game localizations and blueprint class names.
  - Updated embedded UE4SS combat bridge Lua script to directly emit official "Alpha" designations during live combat extraction.

## [v1.5.0] - 2026-09-26

### Added
- **Complete In-Game Expedition Flag Mapping (115 Flags across 48 Zones)**:
  - Exhaustive mapping of all 115 Expedition Flags with dual bilingual support (English and Italian).
  - Multi-tier dynamic resolution (`format_checkpoint_tag`): resolves full SpawnPoint tags, suffix tags, case-insensitive matches, and automatic CamelCase formatting for unmapped future flags.
  - Sub-area disambiguation (e.g. `Crumbling Path` in Sirene vs `Glissando` in Sirene's Dress; Monolith Exterior, Interior, and Peak entrance flags).
- **Official Zone Title Normalization**:
  - Direct translation of internal Unreal Engine map assets into player-facing titles (e.g. `Level_Goblu_Main` -> *Flying Waters*, `Level_SeaCliff` -> *Stone Wave Cliffs*, `Level_CleasFlyingHouse` -> *Flying Manor*, `Level_SimonArea` -> *The Abyss*, `Level_CleasTower` -> *Endless Tower*).
- **Process PID Binding for Discord Rich Presence**:
  - Bound Discord Rich Presence directly to the game's running process PID (`SandFall-Win64-Shipping.exe`) via `pypresence`, preventing collisions with Discord's default game detection.
- **Live Animated Discord Status Previews**:
  - Added authentic recorded animated GIFs (`preview_combat.gif`, `preview_tower.gif`, `preview_antispoiler.gif`) capturing live transitions between exploration, turn-based combat, Endless Tower multi-target trial encounters, and Anti-Spoiler mode.
- **Automated Security Verification & Antivirus Transparency**:
  - Published verified permanent VirusTotal report links for both `Expedition33_RPC.exe` (66/71 clean) and `bridge.zip` (67/68 clean).
  - Added comprehensive technical false-positive disclosures explaining Microsoft Defender cloud ML heuristics (`Trojan:Win32/Wacatac.B!ml`), PyInstaller self-extracting packaging, static AI classifiers, and UE4SS DLL proxying.
  - Added dedicated [SECURITY.md](SECURITY.md) outlining private vulnerability reporting guidelines and build provenance.
- **Discord Developer Portal Compliance & Media Organization**:
  - Added [PRIVACY.md](PRIVACY.md) and [TERMS.md](TERMS.md) covering zero-telemetry local IPC execution, data privacy, and legal terms.
  - Partitioned project media into dedicated `docs/github/` (README official artwork banner and animated GIF previews) and `docs/discord_portal/` (official high-resolution transparent assets at 1024x1024 and 512x512).
- **GitHub Community Infrastructure & Issue Templates**:
  - Added structured GitHub issue form templates (`.github/ISSUE_TEMPLATE/bug_report.yml`, `feature_request.yml`, and `config.yml` linking to GitHub Discussions).
  - Added dedicated `💬 Issues, Feedback & Bug Reports` section in `README.md` with contribution guidelines and pre-submission checklists.
- **UI & Presentation Polish**:
  - Added a centered shields.io total downloads counter in matching `for-the-badge` style directly under the main download executable button.
  - Streamlined `🚀 Quick Start` instructions by removing the redundant manual Discord Registered Games toggle, leveraging autonomous process PID binding.

### Fixed
- **Internal SpawnPoint Enemy Tag Disambiguation (`The Indigo Tree`)**:
  - Corrected tag mapping for The Indigo Tree in Spring Meadows where the internal Unreal Engine level design tagged the spawn point as `Level.SpawnPoint.SpringMeadows.Eveque` (after the Eveque mini-boss guarding the tree), which previously triggered a fallback display of `Spring Meadows (Eveque)`.
- **Single-Entrance Zone Flag Normalization**:
  - Resolved zone entry checkpoints that previously defaulted to generic `(Entrance)` instead of their official in-game flag names (e.g. `Dark Shores` -> `Bloodied Beach`, `Coastal Cave` -> `Forge`, `Sunless Cliffs` -> `Chroma Portal`, `Esoteric Ruins` -> `Lumiere Wrecks`, `The Abyss` -> `Simon`, `Painting Workshop` -> `Broken Conception`).
- **PyInstaller Environment Inheritance on Self-Update**:
  - Eliminated `_MEIPASS2` and `_MEIPASS` environment variable leakage from the parent process during self-update, ensuring the freshly updated executable generates a clean temporary runtime directory without `LoadLibrary` (`python310.dll`) collisions.

### Changed
- **100% Silent PowerShell Auto-Updater Trampoline**:
  - Replaced legacy `cmd.exe / .bat` switch script with an invisible native Windows PowerShell runner (`-WindowStyle Hidden`, `CREATE_NO_WINDOW`).
  - Eliminates flashing black console windows, incorporates file-lock retry loops, adds an antivirus settlement pause, and ensures completely autonomous process relaunch via Windows Shell (`Start-Process`).
- **Modular 4-Tier Architecture Refactoring**:
  - Restructured monolithic detector and root files into four distinct logical modules:
    - `core/`: Application lifecycle, single-instance mutex, Windows startup, and settings.
    - `detection/`: Memory detection, save file parsing, checkpoint resolution, and zone timer tracker.
    - `integrations/`: Discord RPC manager, UE4SS bridge installer, and GitHub release auto-updater.
    - `ui/`: System tray application, icon management, and dynamic context menus.
- **Documentation & Showcase Overhaul**:
  - Completely redesigned `README.md` featuring a horizontal side-by-side animated status showcase, comprehensive bilingual presence matrix (EN/IT), visual architecture tree, and system tray menu guide.
- **License Transition to MIT with Attribution**:
  - Updated the license terms to explicitly mandate visible attribution to the author (SolaneHub) and a direct repository link in all public distributions, forks, or derivative works.
- **CI/CD & Security Enhancements**:
  - Promoted `VT_API_KEY` to job-level environment in `.github/workflows/release.yml`, ensuring step-level conditionals reliably evaluate secret availability.
  - Included `bridge.zip` as a first-class release asset alongside `Expedition33_RPC.exe` and `SHA256SUMS.txt`.

## [v1.4.0] - 2026-09-24

### Added
- **Modern Packaging & Environment Architecture**:
  - Migrated build backend from legacy `setuptools` to `hatchling` (PEP 517/518/621/660), eliminating `*.egg-info` workspace pollution.
  - Adopted `uv` as the project package manager, featuring deterministic dependency resolution via `uv.lock` and Python version pinning to 3.10 via `.python-version`.
  - Adopted PEP 735 `[dependency-groups]` for development tooling (`pyinstaller`, `ruff`, `pyright`), enabling single-command `uv sync`.
- **Release Security & Cryptographic Verification**:
  - Automated SHA-256 checksum generation (`SHA256SUMS.txt`) included with all release artifacts and release notes.
  - GitHub Artifact Attestation (`actions/attest-build-provenance@v2` / Sigstore) for verifiable supply-chain security and build provenance.
  - Automated multi-engine antivirus scanning via VirusTotal (`crazy-max/ghaction-virustotal@v4`) integrated into the release pipeline.
- **Natural Bilingual Presence Phrasing**:
  - Refined combat status to natural gaming conventions:
    - English: `Fighting: <Enemy>` (in encounter) and `In Combat` (generic / anti-spoiler).
    - Italian: `In combattimento con: <Enemy>` (in encounter) and `In combattimento` (generic / anti-spoiler).
  - Enhanced tray status indicators to match the standardized combat phrasing.
- **Semi-Automatic In-App Auto-Updater**:
  - Implemented native `AppUpdater` communicating directly with GitHub Releases API with zero external dependencies.
  - Silent background check on startup with tray toast notification when a newer release is published.
  - Dynamic tray menu item: shows `Check for Updates` or `Update to vX.X.X [Install Now]` with live progress percentage.
  - Cryptographic integrity: verifies SHA-256 hash against `SHA256SUMS.txt` before applying the update.
  - Seamless Windows trampoline: safely replaces running `.exe` via detached switch script and restarts the app automatically.

### Changed
- **CI/CD Pipeline Modernization**:
  - Upgraded GitHub Actions release workflow to use `astral-sh/setup-uv@v5` with `--frozen` lockfile installation and automated pyright type validation.
- **Emoji Removal**:
  - Removed all emojis across application code, Discord presence strings, system tray labels, and documentation to ensure clean display and avoid Windows console encoding conflicts.
- **Code Quality & Linter Enforcement**:
  - Enabled Ruff `ARG` rule (`flake8-unused-arguments`) and VS Code `reportUnusedParameter` severity override to automatically flag unused parameters as warnings.
  - Standardized all `pystray` system tray callbacks, actions, and lambdas to use the catch-all `*_` signature, and replaced the `MenuItem as item` import alias with direct `MenuItem` usage, completely eliminating unused parameter and import warnings across both Pylance and Ruff.
- **Documentation & Configuration Cleanup**:
  - Completely restructured `README.md` with focused installation, security transparency, and tray controls reference.
  - Streamlined `.gitignore` and `pyproject.toml` exclude rules, removing legacy virtualenv, setuptools, and unused cache patterns while tracking `.vscode/settings.json`.

## [v1.3.0] - 2026-09-24

### Added
- **Dynamic Zone Extraction from HUD Widgets**:
  - Zone names are now read directly from the in-game on-screen HUD widgets (`WBP_HUD_LevelNameAnnounce_C`, `WBP_Exploration_HUD_C`, etc.) using UMG property reflection.
  - Displays the official localized zone name exactly as the game shows it (e.g., `Bozze di Verso` in Italian) — no hardcoded dictionaries or manual translations.
  - Falls back to cleaned `UWorld` persistent level name if no HUD widget is active.
- **Real-Time Enemy Name Extraction**:
  - Extracts enemy names during turn-based combat from `AC_jRPG_BattleManager_C.Enemies[]` on the Game Thread.
  - Resolves clean names from actor class Blueprint identifiers (e.g., `BP_Enemy_Battle_Barbasucette_C` → `Barbasucette`, `BP_EnemyBattle_Licorne_C` → `Licorne`).
  - Multi-target grouping with count badges (`Barbasucette, Licorne x2`) and length formatting for Discord Rich Presence.
  - Periodically re-checks enemies every 3 seconds during combat to reflect defeated enemies in real time.
- **Unified Anti-Spoiler Mode**:
  - Interactive toggle button in the tray context menu (`Anti-Spoiler Mode`).
  - Concurrently obscures both enemy names and location zones to prevent story spoilers.
  - Seamless persistence across restarts via Windows Registry (`HKCU\Software\Expedition33_RPC\AntiSpoiler`).

### Fixed
- **Eliminated UObject Pointer Leaks in Enemy Names**:
  - Removed unsafe `tostring()` fallback on UObject property accesses that produced raw memory pointers (`UObject: 0x...`) instead of readable names.
  - Added strict rejection filters for any string containing `UObject:` or `0x` in both the Lua bridge and the Python detector.
- **Engine Crash Prevention**:
  - Eliminated all unsafe StringTable and async UObject dereference calls from the Lua bridge that previously triggered `0xC0000005` Fatal Errors during enemy spawn transitions.
  - All UObject actor access is now exclusively performed within `ExecuteInGameThread()` callbacks.

### Changed
- **Fully Dynamic Localization**: Removed all hardcoded zone name dictionaries (`OFFICIAL_ZONE_NAMES_IT`, manual translations). Everything is extracted dynamically from the running game.
- **UE4SS Hot Reload Enabled**: `EnableHotReloadSystem` set to `1` in `UE4SS-settings.ini`, allowing in-game script reload with `Ctrl+R` without restarting.

## [v1.2.0] - 2026-09-24

### Added
- **Enemy Combat Name Extraction**:
  - Real-time extraction of enemy and boss names during turn-based encounters (e.g., `Fighting: Francois`, `Fighting: Goblu x2`).
  - Resilient multi-tier extraction pipeline querying localized `CharacterName`, `EnemyName`, battle stats components, and cleaned Blueprint actor identifiers.
  - Multi-target grouping with count badges (`x2`, `x3`) and length formatting for Discord Rich Presence.
- **Unified Anti-Spoiler Mode**:
  - Interactive toggle button in the tray context menu (`Anti-Spoiler Mode  [Enabled] / [Disabled]`).
  - Concurrently obscures both enemy names and location zones to prevent story spoilers:
    - Encounters masked to generic `In Combat` (`In combattimento`).
    - Locations masked to `Hidden Location` (`Posizione riservata`).
  - Seamless persistence across restarts via Windows Registry (`HKCU\Software\Expedition33_RPC\AntiSpoiler`).
  - Immediate Rich Presence state synchronization on toggle without restarting the app.

## [v1.1.0] - 2026-09-24

### Added
- **Real-Time Combat Bridge**:
  - Headless, non-intrusive Lua bridge powered by UE4SS interfacing directly with `AC_jRPG_BattleManager_C`.
  - Instant real-time detection of turn-based battle initiation and conclusion without CPU-intensive memory scanning.
  - Silent headless configuration with zero overlays, debug consoles, or gameplay interference.
- **Automatic Bridge Deployment**:
  - Embedded `bridge.zip` bundled directly within the executable.
  - Automatic Steam library discovery (`libraryfolders.vdf`) to detect and deploy into `Sandfall/Binaries/Win64` upon application startup.
  - Context menu toggle in the system tray (`Combat Bridge`) for instant verification, installation, or uninstallation.

## [v1.0.0] - 2026-09-23

### Added
- **Autonomous Game Detection**: Automatic detection of *Clair Obscur: Expedition 33* (`SandFall-Win64-Shipping.exe`) process with continuous background polling.
- **Dynamic Discord Rich Presence**:
  - Live zone & location tracking extracted in real time from `SavesContainer.sav`.
  - Automatic game language detection (`GameUserSettings.ini`) and localized area name formatting.
  - Combat encounter vs. exploration state tracking.
  - Live session duration timer.
  - Autonomous connection management with clean presence release upon game exit.
- **Windows System Tray Application**:
  - Silent notification area presence using an official stylized golden "33" brush icon with transparent alpha.
  - Minimal right-click context menu displaying live game, location, combat, and Discord status.
  - Interactive Windows Startup toggle (`HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run`).
  - Single-instance mutex protection preventing duplicate processes from running simultaneously.
- **Standalone Distribution**:
  - Embedded Base64 icon fallback and bundled assets for portable distribution via PyInstaller.
  - Self-contained executable requiring no external Python installation or manual setup.
- **Codebase Architecture & Tooling**:
  - Modern Python `src/` layout per PEP 517/518/621.
  - Unified configuration in `pyproject.toml` with `ruff` linter/formatter and `pyright` static type checking.
  - Automated GitHub Actions release workflow for compiling and publishing the standalone Windows executable.

