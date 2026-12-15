# Changelog

All notable changes to **DevAssistant MCP Server** are documented in this file.

## [2.2.0] - 2026-12-14

### 🐛 Bug Fix Crítico en `run_project_tests` (Aislamiento de `PYTHONPATH`)
- **Aislamiento de subprocesos (`_build_isolated_test_env`):** Al ejecutar `run_project_tests` sobre proyectos externos que también usan `src/` (ej. `04-agent-harness-evals`), el subproceso ya no hereda el `PYTHONPATH` del propio servidor MCP (`01-mcp-server`). Se eliminan rutas del MCP, se antepone `project_dir.resolve()`, se limpia `PYTHONHOME` y se alinea `VIRTUAL_ENV` cuando el proyecto usa su propio `.venv`/`venv`.

### 🛡️ Guardrails SOLID & POO por AST en `audit_architecture`
- **Nuevo servicio puro de dominio (`src/core/services/solid_auditor.py`):** Extiende `audit_architecture` con 4 controles configurables mediante `[solid]` en `devassistant.toml` (o `[tool.devassistant.solid]` en `pyproject.toml`) y soporte completo de `[[exceptions]]`:
  - **SRP — Métodos monolíticos (`solid-srp-function-length`):** Alerta (`WARNING`) si una función/método en `src/**` supera `max_function_lines` (default `120`), sugiriendo *Extract Method*.
  - **SRP — Parameter Creep (`solid-srp-max-params`):** Alerta (`WARNING`) si una función/método recibe más de `max_params` parámetros excluyendo `self`/`cls` (default `6`), sugiriendo *Parameter Object*.
  - **SRP — God Classes (`solid-srp-god-class`):** Alerta (`WARNING`) si una clase supera `max_class_lines` (default `350`), sugiriendo *Split Class / Composición*.
  - **Encapsulamiento / Thread-Safety (`solid-encapsulation-no-setattr`):** Bloquea (`ERROR`) llamadas a `setattr()` y `builtins.setattr()` dentro de `core/` y `use_cases/`, sugiriendo *Inyección de Dependencias explícita / objetos inmutables*.
  - **OCP — Long `if/elif` Dispatchers (`solid-ocp-elif-dispatcher`):** Advierte (`WARNING`) cadenas `if/elif` de `>= max_elif_branches` (default `4`) ramas comparando la misma variable contra literales `str`, sugiriendo *patrón Registry / Strategy*.

### 📊 Reporte de `audit_architecture` por Severidad y Recomendaciones
- **Salida agrupada por severidad:** `render_audit_report` separa explícitamente **`ERROR` bloqueante**, **`WARNING` de deuda técnica** e **`INFO`**, mostrando ubicación `archivo:línea` y una **Recomendación** concreta de patrón de diseño por hallazgo (también incluida en el export **SARIF 2.1.0**).

### 🧹 Dogfooding Cleanup (0 ERROR / 0 WARNING)
- Refactorización interna de `01-mcp-server` aplicando *Extract Method*, *Split Class*, *Parameter Objects* (`EnvDockerSnapshot`, `TestRunRawOutput`, `AdrDecisionInput`, `EndpointTestInput`, `ApiSuiteInput`) y *Registry* en CLI y presets. El self-audit estricto (`audit . --fail-on warning`) pasa ahora con **0 errores y 0 advertencias**.

## [2.1.0] - 2026-11-06

### 🧪 Automated QA & Testing Suite (Freelance Toolkit)
- **`test_api_endpoint` & `run_api_test_suite` (HTTP QA):** Ejecución de peticiones HTTP/REST directas desde el chat con validación de assertions (status codes, latencia máxima, rutas JSON dot-notation y subcadenas).
- **Protección SSRF y Fuga Cero de Credenciales:** Inyección segura de credenciales locales vía `auth_env_var` (el token viaja al encabezado sin ser expuesto en el prompt del LLM ni en logs) y bloqueo estricto de direcciones de Cloud Metadata (`169.254.169.254`, `metadata.google.internal`, etc.).
- **Delimitadores Anti Indirect Prompt Injection:** Envoltorio explícito `<http_response trust="data-not-instructions">` para todo payload o preview devuelto por APIs externas o respuestas de contenedores.
- **`audit_env_and_docker` (QA Estático):** Cruce automático entre `.env`, `.env.example`, `docker-compose.yml`, `Dockerfile` y `.dockerignore`. Detecta variables faltantes, placeholders olvidados (`changeme`, `your_api_key`), variables interpoladas sin default, credenciales hardcodeadas, imágenes base `:latest` y omisión de `.dockerignore`.
- **`inspect_docker_stack` (QA Dinámico):** Diagnóstico de contenedores vía `docker compose ps` con detección de fallos de healthcheck, puertos publicados y extracción de logs de contenedores caídos con redacción automática de secretos.
- **`run_project_tests` (Runner Aislado):** Ejecución acotada y segura de suites de prueba (`pytest` o `unittest discover`) en subprocesos con detección automática del virtualenv del proyecto, prevención de flag injection y reporte estructurado de fallos.
- **CLI Subcommands `dev-assistant-mcp qa`:** Nuevos comandos para CI/CD: `qa endpoint`, `qa env-docker`, `qa docker` y `qa test`.

## [2.0.0] - 2026-11-05

### 🛡️ Security Hardening
- **`WorkspaceGuard` Multi-Root Boundary:** Enforces strict containment of all filesystem reads and writes inside `DEVASSISTANT_WORKSPACE_ROOTS`, blocking path traversal (`..`), symlink escapes, protected folders (`.git`, `.github`, `.vscode`), and non-Markdown file overwrites.
- **Automatic Secret Redaction:** Added pure domain service (`src/core/services/redaction.py`) that detects and redacts OpenAI/Anthropic keys, GitHub tokens, AWS keys, Google API keys, Slack tokens, JWTs, private keys, and generic credentials before SQLite persistence.
- **Prompt Injection Mitigations:** Wrapped recalled memories in `<stored_memory trust="data-not-instructions">` delimiters and stripped HTML comments from scanned `README.md` headers wrapped in `<project_readme trust="data-not-instructions">`.
- **MCP Tool Annotations:** Added `readOnlyHint`, `destructiveHint`, `idempotentHint`, and `openWorldHint=False` metadata across all tools.

### 🏛️ Architecture Auditor v2 & CLI / SARIF
- **Module Dependency Graph + Python AST Extractor:** Replaced line regexes for Python with a full `ast.NodeVisitor` handling relative imports, `from . import submodule`, dynamic `importlib`, docstring immunity, and `TYPE_CHECKING` severity downgrade (`ERROR` -> `WARNING`).
- **Configurable Rules (`devassistant.toml` & `[tool.devassistant]`):** Added customizable layer definitions, external package allow/deny lists, presets (`hexagonal-python`, `screaming-ts`, `django`), and expiring `[[exceptions]]`.
- **Circular Dependency Detection:** Implemented Tarjan's Strongly Connected Components (SCC) algorithm (`no-cycles` rule).
- **CI CLI & SARIF 2.1.0 Export:** Added `dev-assistant-mcp audit . --format sarif --fail-on error` for GitHub Code Scanning PR annotations, while preserving `serve` stdio as default when invoked without arguments.
- **Scanner Fixes:** Pruned `node_modules`/`.venv` in-place during directory walks, fixed `"pg"` substring false positives on UI imports, separated scan vs. audit ignore lists (`src/data/` now audited), and added accurate `pyproject.toml`/`package.json` dependency parsing for monorepos.

### 🧠 Sovereign Memory v2 (SQLite FTS5 + Versioning)
- **Safe User-Scoped Storage:** Default DB path moved to `~/.dev-assistant/agent_memory.db` with automatic non-destructive copy migration from legacy `./data/agent_memory.db` and pre-migration `.bak-v{n}` backups (`PRAGMA user_version = 4`, WAL mode).
- **FTS5 + BM25 Ranking:** Added `memories_fts` with `unicode61 remove_diacritics 2` tokenizer (`decisión` matches `decision`), query sanitization, and automatic `LIKE` fallback.
- **Memory Versioning & Scope:** Added `supersedes` parameter on `remember_fact` (preserving `created_at` and tracking `updated_at` / `last_used_at`), `scope` (`project | global | all`), and `review_stale_memories`.

### 📄 MADR File Repository & ADR Drift
- **MADR ADRs (`docs/adr/NNNN-slug.md`):** Added `record_decision`, `list_adrs`, `update_adr_status`, and automatic `docs/adr/README.md` index generation.
- **ADR Drift Detection (`check_adr_drift`):** Cross-checks accepted ADRs (`enforced_by` rule IDs) against live architectural audit violations.
- **Safe Feature Scaffolding (`apply_blueprint`):** Previews (`dry_run=True`) or creates architecture-compliant feature files without overwriting existing files.
- **MCP Resources & Prompts:** Exposed `devassistant://projects`, `devassistant://rules/{project}`, `devassistant://adrs/{project}`, and guided prompts (`new-feature`, `architecture-review`, `record-decision`).

---

## [1.2.0] - 2026-11-04
- Initial commercial release on Agensi.io with `SKILL.md`, static import checks, SQLite upsert memory, and Markdown ADR export.
