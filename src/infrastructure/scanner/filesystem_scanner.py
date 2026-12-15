import os
from pathlib import Path
from typing import List, Optional

from ...core.errors import UnparseableFileError
from ...core.models import (
    ArchitectureAuditReport,
    ArchitectureViolation,
    ProjectDetail,
    ProjectSummary,
    Severity,
)
from ...core.ports import (
    IImportExtractor,
    IModuleResolver,
    IProjectConfigLoader,
    IProjectScanner,
)
from ...core.services.rules_engine import (
    ResolvedImportEdge,
    evaluate_project_rules,
)
from ...core.services.solid_auditor import analyze_python_solid
from ..config.toml_loader import TomlProjectConfigLoader
from ..extractors.python_ast import PythonAstExtractor
from ..extractors.typescript_regex import TypescriptRegexExtractor
from ..resolvers.module_resolver import ProjectModuleResolver
from .project_inspector import (
    SCAN_IGNORED_DIRS,
    check_docker,
    check_tests,
    detect_architecture,
    detect_stack_and_tech,
    extract_readme_summary,
    generate_guidelines,
    is_project_dir,
)

AUDIT_IGNORED_DIRS = SCAN_IGNORED_DIRS - {"data"}


class FileSystemProjectScanner(IProjectScanner):
    """Filesystem adapter for scanning, inspecting, and auditing software projects."""

    def __init__(
        self,
        extractors: Optional[List[IImportExtractor]] = None,
        resolver: Optional[IModuleResolver] = None,
        config_loader: Optional[IProjectConfigLoader] = None,
    ) -> None:
        self.extractors: List[IImportExtractor] = extractors or [
            PythonAstExtractor(),
            TypescriptRegexExtractor(),
        ]
        self.resolver: IModuleResolver = resolver or ProjectModuleResolver()
        self.config_loader: IProjectConfigLoader = config_loader or TomlProjectConfigLoader()

    def scan_workspace(self, root_dir: str) -> List[ProjectSummary]:
        results: List[ProjectSummary] = []
        abs_root = os.path.abspath(root_dir)
        if not os.path.isdir(abs_root):
            return results

        for item in sorted(os.listdir(abs_root)):
            item_path = os.path.join(abs_root, item)
            if not os.path.isdir(item_path) or item in SCAN_IGNORED_DIRS or item.startswith("."):
                continue

            if is_project_dir(item_path):
                detail = self.inspect_project(item_path)
                results.append(
                    ProjectSummary(
                        name=detail.name,
                        path=detail.path,
                        stack=detail.stack,
                        detected_architectures=detail.detected_architectures,
                        technologies=detail.technologies,
                        has_tests=detail.has_tests,
                        has_docker=detail.has_docker,
                    )
                )

        return results

    def inspect_project(self, project_path: str) -> ProjectDetail:
        abs_path = os.path.abspath(project_path)
        name = os.path.basename(abs_path)

        stack, technologies = detect_stack_and_tech(abs_path)
        architectures, key_dirs = detect_architecture(abs_path)
        has_tests = check_tests(abs_path)
        has_docker = check_docker(abs_path)
        summary_desc = extract_readme_summary(abs_path)
        guidelines = generate_guidelines(stack, architectures)

        return ProjectDetail(
            name=name,
            path=abs_path,
            stack=stack,
            detected_architectures=architectures,
            technologies=technologies,
            has_tests=has_tests,
            has_docker=has_docker,
            key_directories=key_dirs,
            architecture_guidelines=guidelines,
            summary_description=summary_desc,
        )

    def audit_architecture(self, project_path: str) -> ArchitectureAuditReport:
        abs_path = Path(project_path).resolve()
        name = abs_path.name
        stack, _ = detect_stack_and_tech(str(abs_path))
        architectures, _ = detect_architecture(str(abs_path))

        pattern_names = [a.value for a in architectures]
        rules = self.config_loader.load(abs_path, pattern_names, stack.value)

        edges: List[ResolvedImportEdge] = []
        solid_findings: List[ArchitectureViolation] = []
        parse_findings: List[ArchitectureViolation] = []
        files_scanned = 0

        for root, dirs, files in os.walk(abs_path):
            dirs[:] = [
                d for d in dirs if d not in AUDIT_IGNORED_DIRS and not d.startswith(".")
            ]
            for fname in sorted(files):
                fpath = Path(root) / fname
                extractor = self._find_extractor(fpath)
                if not extractor:
                    continue

                try:
                    if fpath.stat().st_size > 2_000_000:
                        continue
                except OSError:
                    continue

                files_scanned += 1
                rel_source = fpath.relative_to(abs_path).as_posix()

                try:
                    import_refs = extractor.extract(fpath, abs_path)
                except UnparseableFileError as exc:
                    parse_findings.append(
                        ArchitectureViolation(
                            rule_id="unparseable-file",
                            file_path=rel_source,
                            line_number=1,
                            offending_statement="<syntax or encoding error>",
                            rule_broken=f"File could not be parsed: {exc.cause}",
                            severity=Severity.INFO,
                        )
                    )
                    continue

                for ref in import_refs:
                    internal_target = self.resolver.resolve_internal(
                        ref.module, fpath, abs_path
                    )
                    if internal_target is not None:
                        edges.append(
                            ResolvedImportEdge(
                                source_file=rel_source,
                                import_ref=ref,
                                target_file=internal_target.as_posix(),
                                external_package=None,
                            )
                        )
                    elif not self.resolver.is_stdlib(ref.module, fpath):
                        edges.append(
                            ResolvedImportEdge(
                                source_file=rel_source,
                                import_ref=ref,
                                target_file=None,
                                external_package=ref.module,
                            )
                        )

                if rules.solid.enabled and fpath.suffix.lower() == ".py":
                    try:
                        py_source = fpath.read_text(encoding="utf-8", errors="replace")
                        solid_findings.extend(
                            analyze_python_solid(py_source, rel_source, rules)
                        )
                    except OSError:
                        pass

        rule_violations = evaluate_project_rules(edges=edges, rules=rules)
        all_violations = rule_violations + solid_findings + parse_findings

        return ArchitectureAuditReport(
            project_name=name,
            project_path=str(abs_path),
            preset_used=rules.preset,
            detected_architectures=architectures,
            files_scanned=files_scanned,
            violations=all_violations,
        )

    def _find_extractor(self, file_path: Path) -> Optional[IImportExtractor]:
        for ext in self.extractors:
            if ext.supports(file_path):
                return ext
        return None
