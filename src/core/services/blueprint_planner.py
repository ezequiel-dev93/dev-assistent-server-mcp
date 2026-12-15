import re
from typing import List
from ..models import (
    ArchitecturePattern,
    BlueprintFileItem,
    BlueprintPlan,
    ProjectStack,
)


def _plan_hexagonal_files(
    slug: str, pascal: str, stack: ProjectStack, technologies: List[str]
) -> List[BlueprintFileItem]:
    files = [
        BlueprintFileItem(
            relative_path=f"src/core/{slug}/domain/{slug}.py",
            description="Entidades de negocio puras",
            layer="domain",
            template_content=(
                "from dataclasses import dataclass\n\n\n"
                "@dataclass(frozen=True)\n"
                f"class {pascal}Entity:\n"
                "    id: str\n"
            ),
        ),
        BlueprintFileItem(
            relative_path=f"src/core/{slug}/ports/{slug}_repository.py",
            description=f"Interfaces (I{pascal}Repository)",
            layer="ports",
            template_content=(
                "from abc import ABC, abstractmethod\n"
                "from typing import Optional\n"
                f"from src.core.{slug}.domain.{slug} import {pascal}Entity\n\n\n"
                f"class I{pascal}Repository(ABC):\n"
                "    @abstractmethod\n"
                f"    def get_by_id(self, entity_id: str) -> Optional[{pascal}Entity]:\n"
                "        pass\n"
            ),
        ),
        BlueprintFileItem(
            relative_path=f"src/core/{slug}/use_cases/get_{slug}.py",
            description="Casos de uso de la aplicación",
            layer="application",
            template_content=(
                "from typing import Optional\n"
                f"from src.core.{slug}.domain.{slug} import {pascal}Entity\n"
                f"from src.core.{slug}.ports.{slug}_repository import I{pascal}Repository\n\n\n"
                f"class Get{pascal}UseCase:\n"
                f"    def __init__(self, repository: I{pascal}Repository) -> None:\n"
                "        self.repository = repository\n\n"
                f"    def execute(self, entity_id: str) -> Optional[{pascal}Entity]:\n"
                "        return self.repository.get_by_id(entity_id)\n"
            ),
        ),
        BlueprintFileItem(
            relative_path=f"src/infrastructure/adapters/{slug}/sqlite_{slug}_repository.py",
            description="Adaptador concreto de persistencia",
            layer="infrastructure",
            template_content=(
                "from typing import Optional\n"
                f"from src.core.{slug}.domain.{slug} import {pascal}Entity\n"
                f"from src.core.{slug}.ports.{slug}_repository import I{pascal}Repository\n\n\n"
                f"class Sqlite{pascal}Repository(I{pascal}Repository):\n"
                f"    def get_by_id(self, entity_id: str) -> Optional[{pascal}Entity]:\n"
                "        return None\n"
            ),
        ),
    ]
    if stack == ProjectStack.FASTAPI or "fastapi" in technologies:
        files.append(
            BlueprintFileItem(
                relative_path=f"src/api/routers/{slug}.py",
                description="Endpoint FastAPI desacoplado",
                layer="entrypoint",
                template_content=(
                    "from fastapi import APIRouter\n\n"
                    f"router = APIRouter(prefix='/{slug}', tags=['{slug}'])\n"
                ),
            )
        )
    return files


def _plan_screaming_files(slug: str, pascal: str, stack: ProjectStack) -> List[BlueprintFileItem]:
    ext = "astro" if stack == ProjectStack.ASTRO else "tsx"
    card_tpl = (
        f"<!-- {pascal}Card component -->\n"
        if ext == "astro"
        else f"export function {pascal}Card() {{\n  return null;\n}}\n"
    )
    return [
        BlueprintFileItem(
            relative_path=f"src/modules/{slug}/components/{pascal}Card.{ext}",
            description="Componentes UI de la feature",
            layer="ui",
            template_content=card_tpl,
        ),
        BlueprintFileItem(
            relative_path=f"src/modules/{slug}/services/{slug}.service.ts",
            description="Llamadas a API o servicios de dominio",
            layer="services",
            template_content=f"export async function fetch{pascal}() {{\n  return [];\n}}\n",
        ),
        BlueprintFileItem(
            relative_path=f"src/modules/{slug}/types/{slug}.types.ts",
            description="Tipos TypeScript específicos",
            layer="types",
            template_content=f"export interface {pascal}Item {{\n  id: string;\n}}\n",
        ),
        BlueprintFileItem(
            relative_path=f"src/modules/{slug}/index.ts",
            description="Exportaciones públicas del módulo",
            layer="module_index",
            template_content=f"export * from './types/{slug}.types';\nexport * from './services/{slug}.service';\n",
        ),
    ]


def _plan_flat_files(slug: str, pascal: str) -> List[BlueprintFileItem]:
    return [
        BlueprintFileItem(
            relative_path=f"src/{slug}/__init__.py",
            description="Inicializador del módulo",
            layer="module",
            template_content="",
        ),
        BlueprintFileItem(
            relative_path=f"src/{slug}/service.py",
            description="Lógica del servicio",
            layer="service",
            template_content=f"class {pascal}Service:\n    pass\n",
        ),
    ]


def plan_feature_blueprint(
    project_name: str,
    feature_name: str,
    stack: ProjectStack,
    architectures: List[ArchitecturePattern],
    technologies: List[str],
) -> BlueprintPlan:
    """Generates a deterministic, architecture-compliant file plan for a new feature."""
    slug = (
        re.sub(r"[^a-z0-9_]+", "_", feature_name.strip().lower().replace("-", "_")).strip("_")
        or "feature"
    )
    pascal = "".join(part.capitalize() for part in slug.split("_"))

    if ArchitecturePattern.HEXAGONAL in architectures:
        files = _plan_hexagonal_files(slug, pascal, stack, technologies)
    elif ArchitecturePattern.SCREAMING in architectures:
        files = _plan_screaming_files(slug, pascal, stack)
    else:
        files = _plan_flat_files(slug, pascal)

    return BlueprintPlan(
        project_name=project_name,
        feature_name=feature_name,
        slug=slug,
        detected_architectures=architectures,
        files=files,
        dry_run=True,
    )
