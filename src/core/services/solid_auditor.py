import ast
from datetime import date
from typing import Dict, List, Optional, Set, Union

from ..models import ArchitectureViolation, ProjectRules, Severity, SolidRulesConfig
from .rules_engine import _find_matching_exception, _glob_matches, _is_expired

RULE_SRP_FUNCTION_LENGTH = "solid-srp-function-length"
RULE_SRP_MAX_PARAMS = "solid-srp-max-params"
RULE_SRP_GOD_CLASS = "solid-srp-god-class"
RULE_ENCAPSULATION_NO_SETATTR = "solid-encapsulation-no-setattr"
RULE_OCP_ELIF_DISPATCHER = "solid-ocp-elif-dispatcher"


def _matches_any_glob(rel_path: str, globs: List[str]) -> bool:
    return any(_glob_matches(rel_path, pat) for pat in globs)


def _is_str_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_str_collection(node: ast.AST) -> bool:
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and node.elts:
        return all(_is_str_constant(elt) for elt in node.elts)
    return False


def _extract_string_dispatch_target(test: ast.expr) -> Optional[str]:
    """
    Returns the normalized target expression string if `test` compares a variable/attribute
    against string literal(s) (e.g. `mode == 'fast'`, `kind in ('a', 'b')`, or `x == 'a' or x == 'b'`).
    """
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) and test.values:
        targets = {_extract_string_dispatch_target(v) for v in test.values}
        if len(targets) == 1:
            return next(iter(targets))
        return None

    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return None

    op = test.ops[0]
    left = test.left
    right = test.comparators[0]

    target_node: Optional[ast.expr] = None
    if isinstance(op, ast.Eq):
        if _is_str_constant(right) and not _is_str_constant(left):
            target_node = left
        elif _is_str_constant(left) and not _is_str_constant(right):
            target_node = right
    elif isinstance(op, ast.In):
        if _is_str_collection(right) and not _is_str_constant(left):
            target_node = left

    if target_node is None:
        return None

    try:
        return ast.unparse(target_node)
    except Exception:
        return None


def _is_setattr_call(node: ast.Call) -> bool:
    fn = node.func
    if isinstance(fn, ast.Name) and fn.id == "setattr":
        return True
    if (
        isinstance(fn, ast.Attribute)
        and fn.attr == "setattr"
        and isinstance(fn.value, ast.Name)
        and fn.value.id == "builtins"
    ):
        return True
    return False


def _count_effective_params(node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> int:
    pos_args = list(node.args.posonlyargs) + list(node.args.args)
    if pos_args and pos_args[0].arg in ("self", "cls"):
        pos_args = pos_args[1:]
    return len(pos_args) + len(node.args.kwonlyargs)


class _SolidAstVisitor(ast.NodeVisitor):
    """Collects SOLID & OOP guardrail violations from a parsed Python AST."""

    def __init__(
        self,
        source: str,
        rel_path: str,
        config: SolidRulesConfig,
        in_srp_ocp_scope: bool,
        in_setattr_scope: bool,
    ) -> None:
        self.source = source
        self.rel_path = rel_path
        self.config = config
        self.in_srp_ocp_scope = in_srp_ocp_scope
        self.in_setattr_scope = in_setattr_scope
        self.findings: List[ArchitectureViolation] = []
        self._class_stack: List[str] = []
        self._visited_if_ids: Set[int] = set()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if self.in_srp_ocp_scope and node.end_lineno is not None:
            line_count = node.end_lineno - node.lineno + 1
            if line_count > self.config.max_class_lines:
                self.findings.append(
                    ArchitectureViolation(
                        rule_id=RULE_SRP_GOD_CLASS,
                        file_path=self.rel_path,
                        line_number=node.lineno,
                        offending_statement=f"class {node.name} [{line_count} líneas]",
                        rule_broken=(
                            f"SRP / God Class [{RULE_SRP_GOD_CLASS}]: La clase '{node.name}' "
                            f"supera el límite de {self.config.max_class_lines} líneas ({line_count} líneas)."
                        ),
                        severity=self.config.god_class_severity,
                        recommendation=(
                            "Aplicar Split Class / Composición: dividir responsabilidades en "
                            "colaboradores cohesivos o adaptadores especializados."
                        ),
                    )
                )

        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def _visit_callable(self, node: Union[ast.FunctionDef, ast.AsyncFunctionDef]) -> None:
        if self.in_srp_ocp_scope:
            qual_name = (
                f"{self._class_stack[-1]}.{node.name}" if self._class_stack else node.name
            )
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"

            if node.end_lineno is not None:
                line_count = node.end_lineno - node.lineno + 1
                if line_count > self.config.max_function_lines:
                    self.findings.append(
                        ArchitectureViolation(
                            rule_id=RULE_SRP_FUNCTION_LENGTH,
                            file_path=self.rel_path,
                            line_number=node.lineno,
                            offending_statement=f"{prefix} {qual_name}(...) [{line_count} líneas]",
                            rule_broken=(
                                f"SRP / Método Monolítico [{RULE_SRP_FUNCTION_LENGTH}]: '{qual_name}' "
                                f"supera el límite de {self.config.max_function_lines} líneas ({line_count} líneas)."
                            ),
                            severity=self.config.srp_severity,
                            recommendation=(
                                "Aplicar Extract Method: extraer sub-pasos en helpers privados "
                                "cohesivos o servicios de dominio dedicados."
                            ),
                        )
                    )

            param_count = _count_effective_params(node)
            if param_count > self.config.max_params:
                self.findings.append(
                    ArchitectureViolation(
                        rule_id=RULE_SRP_MAX_PARAMS,
                        file_path=self.rel_path,
                        line_number=node.lineno,
                        offending_statement=f"{prefix} {qual_name}({param_count} params)",
                        rule_broken=(
                            f"SRP / Parameter Creep [{RULE_SRP_MAX_PARAMS}]: '{qual_name}' "
                            f"recibe {param_count} parámetros (máximo permitido: {self.config.max_params})."
                        ),
                        severity=self.config.srp_severity,
                        recommendation=(
                            "Aplicar Parameter Object: agrupar argumentos relacionados en un "
                            "dataclass o modelo Pydantic BaseModel."
                        ),
                    )
                )

        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_callable(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_callable(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.in_setattr_scope and _is_setattr_call(node):
            seg = ast.get_source_segment(self.source, node) or "setattr(...)"
            stmt = seg.splitlines()[0].strip()
            self.findings.append(
                ArchitectureViolation(
                    rule_id=RULE_ENCAPSULATION_NO_SETATTR,
                    file_path=self.rel_path,
                    line_number=node.lineno,
                    offending_statement=stmt,
                    rule_broken=(
                        f"Encapsulamiento / Thread-Safety [{RULE_ENCAPSULATION_NO_SETATTR}]: "
                        "Llamada prohibida a setattr() dentro de core/ o use_cases/ (mutación por reflexión)."
                    ),
                    severity=self.config.setattr_severity,
                    recommendation=(
                        "Usar Inyección de Dependencias explícita por constructor (Ports & Adapters) "
                        "o modelos inmutables (frozen=True / model_copy) en lugar de mutar estado con setattr()."
                    ),
                )
            )
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        if self.in_srp_ocp_scope and id(node) not in self._visited_if_ids:
            target_counts: Dict[str, int] = {}
            cur: Optional[ast.If] = node
            while cur is not None:
                self._visited_if_ids.add(id(cur))
                target = _extract_string_dispatch_target(cur.test)
                if target is not None:
                    target_counts[target] = target_counts.get(target, 0) + 1
                if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
                    cur = cur.orelse[0]
                else:
                    cur = None

            if target_counts:
                top_target, top_count = max(target_counts.items(), key=lambda kv: kv[1])
                if top_count >= self.config.max_elif_branches:
                    self.findings.append(
                        ArchitectureViolation(
                            rule_id=RULE_OCP_ELIF_DISPATCHER,
                            file_path=self.rel_path,
                            line_number=node.lineno,
                            offending_statement=(
                                f"if/elif dispatcher sobre '{top_target}' ({top_count} ramas string)"
                            ),
                            rule_broken=(
                                f"OCP / Long if-elif Dispatcher [{RULE_OCP_ELIF_DISPATCHER}]: "
                                f"Cadena de {top_count} ramas comparando '{top_target}' contra literales string "
                                f"(umbral: {self.config.max_elif_branches})."
                            ),
                            severity=self.config.ocp_severity,
                            recommendation=(
                                "Aplicar patrón Registry (dict[str, Callable]) o Strategy polimórfico "
                                "para soportar nuevas variantes sin modificar la cadena condicional."
                            ),
                        )
                    )

        self.generic_visit(node)


def analyze_python_solid(
    source: str,
    rel_file_path: str,
    rules: ProjectRules,
    today_iso: Optional[str] = None,
) -> List[ArchitectureViolation]:
    """
    Pure domain service that evaluates configurable SOLID & OOP guardrails
    (SRP function length & parameter creep, God Classes, setattr encapsulation,
    and OCP if/elif string dispatchers) on Python source code via AST.
    """
    cfg = rules.solid
    if not cfg.enabled:
        return []

    norm_path = rel_file_path.replace("\\", "/")
    in_srp_ocp = _matches_any_glob(norm_path, cfg.scope_globs)
    in_setattr = _matches_any_glob(norm_path, cfg.disallow_setattr_globs)
    if not in_srp_ocp and not in_setattr:
        return []

    try:
        tree = ast.parse(source, filename=norm_path)
    except SyntaxError:
        return []

    visitor = _SolidAstVisitor(
        source=source,
        rel_path=norm_path,
        config=cfg,
        in_srp_ocp_scope=in_srp_ocp,
        in_setattr_scope=in_setattr,
    )
    visitor.visit(tree)

    current_date = today_iso or date.today().isoformat()
    final_violations: List[ArchitectureViolation] = []
    for finding in visitor.findings:
        matched_exc = _find_matching_exception(finding.rule_id, norm_path, rules.exceptions)
        if matched_exc is not None:
            if _is_expired(matched_exc.expires, current_date):
                final_violations.append(
                    ArchitectureViolation(
                        rule_id=finding.rule_id,
                        file_path=finding.file_path,
                        line_number=finding.line_number,
                        offending_statement=finding.offending_statement,
                        rule_broken=(
                            f"Expired exception ({matched_exc.expires}) for rule '{finding.rule_id}': "
                            f"{finding.rule_broken} Reason: {matched_exc.reason}"
                        ),
                        severity=Severity.ERROR,
                        recommendation=finding.recommendation,
                    )
                )
            continue
        final_violations.append(finding)

    return final_violations
