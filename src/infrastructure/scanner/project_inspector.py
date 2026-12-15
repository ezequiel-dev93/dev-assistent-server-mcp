import json
import os
import re
from typing import List, Optional, Set, Tuple

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

from ...core.models import ArchitecturePattern, ProjectStack

SCAN_IGNORED_DIRS = {
    ".git",
    ".idea",
    ".vscode",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    ".astro",
    ".next",
    ".turbo",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "data",
}

_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_REQ_NAME_RE = re.compile(r"^([A-Za-z0-9_\-\.]+)")

PYTHON_TECH_MAP = {
    "fastapi": "fastapi",
    "streamlit": "streamlit",
    "django": "django",
    "sqlalchemy": "sqlalchemy",
    "alembic": "alembic",
    "redis": "redis",
    "pydantic": "pydantic",
    "arq": "arq",
    "celery": "celery",
    "stripe": "stripe",
    "mercadopago": "mercadopago",
    "pgvector": "pgvector",
    "boto3": "boto3",
    "slowapi": "slowapi",
    "python-jose": "jose",
    "jose": "jose",
    "pyjwt": "pyjwt",
    "openai": "openai",
    "anthropic": "anthropic",
    "google-genai": "google-genai",
    "google-generativeai": "google-generativeai",
    "httpx": "httpx",
    "mcp": "mcp",
}


def is_project_dir(dir_path: str) -> bool:
    project_indicators = [
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "Pipfile",
        "astro.config.mjs",
        "next.config.js",
        "next.config.mjs",
        "next.config.ts",
        "Dockerfile",
        "src",
    ]
    return any(os.path.exists(os.path.join(dir_path, ind)) for ind in project_indicators)


def _detect_node_stack(dir_path: str, technologies: Set[str]) -> ProjectStack:
    pkg_json_path = os.path.join(dir_path, "package.json")
    if not os.path.exists(pkg_json_path):
        return ProjectStack.UNKNOWN

    try:
        with open(pkg_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        dep_keys = {k.lower() for k in deps.keys()}

        if "astro" in dep_keys:
            node_stack = ProjectStack.ASTRO
            technologies.add("astro")
        elif "next" in dep_keys:
            node_stack = ProjectStack.NEXTJS
            technologies.add("nextjs")
        elif "@nestjs/core" in dep_keys:
            node_stack = ProjectStack.NESTJS
            technologies.add("nestjs")
        elif "react" in dep_keys:
            node_stack = ProjectStack.REACT
            technologies.add("react")
        else:
            node_stack = ProjectStack.NODE_GENERIC

        for tech_key in (
            "supabase",
            "@supabase/supabase-js",
            "@supabase/ssr",
            "stripe",
            "mercadopago",
            "tailwindcss",
            "typescript",
            "zod",
            "@modelcontextprotocol/sdk",
        ):
            if tech_key in dep_keys:
                technologies.add(tech_key)
        return node_stack
    except Exception:
        return ProjectStack.UNKNOWN


def _detect_python_stack(dir_path: str, technologies: Set[str]) -> ProjectStack:
    py_stack = ProjectStack.UNKNOWN
    py_deps: Set[str] = set()

    pyproject_path = os.path.join(dir_path, "pyproject.toml")
    if os.path.isfile(pyproject_path):
        py_stack = ProjectStack.PYTHON_GENERIC
        try:
            with open(pyproject_path, "rb") as f:
                py_data = tomllib.load(f)
            raw_deps: List[str] = list(py_data.get("project", {}).get("dependencies", []))
            opt_deps = py_data.get("project", {}).get("optional-dependencies", {})
            if isinstance(opt_deps, dict):
                for extra_list in opt_deps.values():
                    if isinstance(extra_list, list):
                        raw_deps.extend(str(x) for x in extra_list)
            poetry_deps = py_data.get("tool", {}).get("poetry", {}).get("dependencies", {})
            if isinstance(poetry_deps, dict):
                raw_deps.extend(poetry_deps.keys())

            for spec in raw_deps:
                m = _REQ_NAME_RE.match(spec.strip())
                if m:
                    py_deps.add(m.group(1).lower().replace("_", "-"))
        except Exception:
            pass

    for req_file in ("requirements.txt", "Pipfile"):
        req_path = os.path.join(dir_path, req_file)
        if not os.path.isfile(req_path):
            continue
        if py_stack == ProjectStack.UNKNOWN:
            py_stack = ProjectStack.PYTHON_GENERIC
        try:
            with open(req_path, "r", encoding="utf-8") as f:
                for raw_line in f:
                    line = raw_line.split("#")[0].strip()
                    if not line or line.startswith("-"):
                        continue
                    m = _REQ_NAME_RE.match(line)
                    if m:
                        py_deps.add(m.group(1).lower().replace("_", "-"))
        except Exception:
            pass

    for dep_name in py_deps:
        if dep_name in PYTHON_TECH_MAP:
            technologies.add(PYTHON_TECH_MAP[dep_name])

    if "fastapi" in py_deps:
        return ProjectStack.FASTAPI
    if "django" in py_deps:
        return ProjectStack.DJANGO
    if "streamlit" in py_deps:
        return ProjectStack.STREAMLIT
    return py_stack


def detect_stack_and_tech(dir_path: str) -> Tuple[ProjectStack, List[str]]:
    technologies: Set[str] = set()
    node_stack = _detect_node_stack(dir_path, technologies)
    py_stack = _detect_python_stack(dir_path, technologies)

    if node_stack not in (ProjectStack.UNKNOWN, ProjectStack.NODE_GENERIC):
        primary_stack = node_stack
    elif py_stack not in (ProjectStack.UNKNOWN, ProjectStack.PYTHON_GENERIC):
        primary_stack = py_stack
    elif node_stack != ProjectStack.UNKNOWN:
        primary_stack = node_stack
    else:
        primary_stack = py_stack

    return primary_stack, sorted(technologies)


def detect_architecture(dir_path: str) -> Tuple[List[ArchitecturePattern], List[str]]:
    patterns: List[ArchitecturePattern] = []
    found_dirs: Set[str] = set()

    for root, dirs, _ in os.walk(dir_path):
        dirs[:] = [d for d in dirs if d not in SCAN_IGNORED_DIRS and not d.startswith(".")]
        rel_root = os.path.relpath(root, dir_path).replace("\\", "/")
        for d in dirs:
            found_dirs.add(d if rel_root == "." else f"{rel_root}/{d}")

    dir_names = {os.path.basename(d).lower() for d in found_dirs}

    if ("ports" in dir_names and "adapters" in dir_names) or (
        "core" in dir_names and "infrastructure" in dir_names
    ):
        patterns.append(ArchitecturePattern.HEXAGONAL)

    if "modules" in dir_names or "features" in dir_names:
        patterns.append(ArchitecturePattern.SCREAMING)

    if "domain" in dir_names and "application" in dir_names:
        if ArchitecturePattern.HEXAGONAL not in patterns:
            patterns.append(ArchitecturePattern.CLEAN_LAYERED)

    if not patterns:
        patterns.append(ArchitecturePattern.FLAT)

    structural_keys = {
        "core",
        "domain",
        "infrastructure",
        "application",
        "modules",
        "features",
        "components",
        "api",
        "routes",
        "pages",
        "services",
        "adapters",
        "ports",
    }
    key_structural_dirs = [
        d for d in sorted(found_dirs) if any(k in d.split("/") for k in structural_keys)
    ]
    return patterns, key_structural_dirs[:15]


def check_tests(dir_path: str) -> bool:
    return any(os.path.isdir(os.path.join(dir_path, ind)) for ind in ("tests", "test", "__tests__"))


def check_docker(dir_path: str) -> bool:
    docker_files = ("Dockerfile", "docker-compose.yml", "compose.yaml", "compose.yml")
    return any(os.path.isfile(os.path.join(dir_path, f)) for f in docker_files)


def extract_readme_summary(dir_path: str) -> Optional[str]:
    for candidate in ("README.md", "Readme.md", "README.es.md"):
        readme_path = os.path.join(dir_path, candidate)
        if os.path.isfile(readme_path):
            try:
                with open(readme_path, "r", encoding="utf-8", errors="replace") as f:
                    raw_text = f.read(4096)
                cleaned = _HTML_COMMENT_RE.sub("", raw_text)
                lines = [line.strip() for line in cleaned.splitlines()[:12] if line.strip()]
                summary = "\n".join(lines[:6])
                return summary[:600] if summary else None
            except Exception:
                pass
    return None


def generate_guidelines(
    stack: ProjectStack, architectures: List[ArchitecturePattern]
) -> List[str]:
    guidelines: List[str] = []

    if ArchitecturePattern.HEXAGONAL in architectures:
        guidelines.append(
            "Arquitectura Hexagonal (Backend): Mantener la lógica de negocio pura en core/domain. "
            "Definir contratos (interfaces/puertos) y colocar dependencias externas en infrastructure/adapters."
        )
    if ArchitecturePattern.SCREAMING in architectures:
        guidelines.append(
            "Screaming Architecture (Frontend/Módulos): Organizar por dominio/feature en modules/ o features/. "
            "Cada módulo encapsula sus componentes, tipos, servicios y llamadas a API."
        )
    if stack == ProjectStack.ASTRO:
        guidelines.append(
            "Astro: Priorizar renderizado estático/islas. Cargar componentes interactivos con client:load o client:idle solo cuando sea indispensable."
        )
    elif stack == ProjectStack.FASTAPI:
        guidelines.append(
            "FastAPI: Usar tipado estricto con Pydantic v2, inyección de dependencias (Depends) y SQLAlchemy 2.0 moderno."
        )

    return guidelines
