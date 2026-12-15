import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.errors import ConfigError
from src.core.models import ProjectRules, RuleException, Severity, SolidRulesConfig
from src.core.services.solid_auditor import (
    RULE_ENCAPSULATION_NO_SETATTR,
    RULE_OCP_ELIF_DISPATCHER,
    RULE_SRP_FUNCTION_LENGTH,
    RULE_SRP_GOD_CLASS,
    RULE_SRP_MAX_PARAMS,
    analyze_python_solid,
)
from src.infrastructure.config.toml_loader import TomlProjectConfigLoader
from src.infrastructure.reporting.sarif import format_audit_sarif
from src.infrastructure.scanner.filesystem_scanner import FileSystemProjectScanner
from src.tools.markdown_presenter import render_audit_report
from src.tools.project_tools import ProjectTools


class TestSolidAstAuditor(unittest.TestCase):
    def test_srp_monolithic_function_and_parameter_creep(self):
        # 125-line function -> triggers solid-srp-function-length
        body_lines = "\n".join(f"    x = {i}" for i in range(125))
        src_long = f"def giant_orchestrator(a, b):\n{body_lines}\n    return x\n"

        rules = ProjectRules()
        findings = analyze_python_solid(src_long, "src/core/service.py", rules)
        self.assertEqual([f.rule_id for f in findings], [RULE_SRP_FUNCTION_LENGTH])
        self.assertEqual(findings[0].severity, Severity.WARNING)
        self.assertIn("Extract Method", findings[0].recommendation or "")

        # Method with 6 effective params (self excluded) -> OK; 7 effective params -> WARNING
        src_params = (
            "class OrderService:\n"
            "    def ok_method(self, a, b, c, d, e, f):\n"
            "        return a\n\n"
            "    def too_many(self, a, b, c, d, e, f, g):\n"
            "        return g\n"
        )
        param_findings = analyze_python_solid(src_params, "src/use_cases/orders.py", rules)
        self.assertEqual(len(param_findings), 1)
        self.assertEqual(param_findings[0].rule_id, RULE_SRP_MAX_PARAMS)
        self.assertEqual(param_findings[0].line_number, 5)
        self.assertIn("Parameter Object", param_findings[0].recommendation or "")

    def test_srp_god_class(self):
        methods = "\n".join(
            f"    def m_{i}(self):\n        return {i}\n" for i in range(180)
        )
        src_god = f"class MegaFacade:\n{methods}\n"

        rules = ProjectRules()
        findings = analyze_python_solid(src_god, "src/application/facade.py", rules)
        god_findings = [f for f in findings if f.rule_id == RULE_SRP_GOD_CLASS]
        self.assertEqual(len(god_findings), 1)
        self.assertEqual(god_findings[0].severity, Severity.WARNING)
        self.assertIn("Split Class", god_findings[0].recommendation or "")

    def test_encapsulation_setattr_forbidden_in_core_and_use_cases_only(self):
        src = (
            "import builtins\n"
            "def mutate(adapter):\n"
            "    setattr(adapter, 'timeout', 30)\n"
            "    builtins.setattr(adapter, 'retries', 5)\n"
        )
        rules = ProjectRules()

        core_findings = analyze_python_solid(src, "src/core/runner.py", rules)
        self.assertEqual(len(core_findings), 2)
        self.assertTrue(all(f.rule_id == RULE_ENCAPSULATION_NO_SETATTR for f in core_findings))
        self.assertTrue(all(f.severity == Severity.ERROR for f in core_findings))
        self.assertIn("Inyección de Dependencias", core_findings[0].recommendation or "")

        uc_findings = analyze_python_solid(src, "src/use_cases/execute.py", rules)
        self.assertEqual(len(uc_findings), 2)

        # Allowed in infrastructure layer (outside core/ and use_cases/)
        infra_findings = analyze_python_solid(src, "src/infrastructure/adapter.py", rules)
        self.assertEqual(
            [f for f in infra_findings if f.rule_id == RULE_ENCAPSULATION_NO_SETATTR],
            [],
        )

    def test_ocp_long_if_elif_string_dispatcher(self):
        src_4_branches = (
            "def route(provider: str):\n"
            "    if provider == 'openai':\n"
            "        return 1\n"
            "    elif provider == 'anthropic':\n"
            "        return 2\n"
            "    elif provider in ('gemini', 'vertex'):\n"
            "        return 3\n"
            "    elif provider == 'local':\n"
            "        return 4\n"
            "    return 0\n"
        )
        rules = ProjectRules()
        findings = analyze_python_solid(src_4_branches, "src/core/router.py", rules)
        self.assertEqual(len(findings), 1)  # Must NOT double-count inner elif nodes
        self.assertEqual(findings[0].rule_id, RULE_OCP_ELIF_DISPATCHER)
        self.assertEqual(findings[0].line_number, 2)
        self.assertEqual(findings[0].severity, Severity.WARNING)
        self.assertIn("Registry", findings[0].recommendation or "")

        # 3 branches -> below default threshold (4) -> OK
        src_3_branches = (
            "def route(provider: str):\n"
            "    if provider == 'openai':\n"
            "        return 1\n"
            "    elif provider == 'anthropic':\n"
            "        return 2\n"
            "    elif provider == 'gemini':\n"
            "        return 3\n"
            "    return 0\n"
        )
        self.assertEqual(
            analyze_python_solid(src_3_branches, "src/core/router.py", rules),
            [],
        )

    def test_solid_exceptions_active_and_expired(self):
        src = "def many(a, b, c, d, e, f, g):\n    return a\n"
        active_rules = ProjectRules(
            exceptions=[
                RuleException(
                    rule=RULE_SRP_MAX_PARAMS,
                    files=["src/server.py"],
                    reason="MCP schema contract",
                    expires="2099-12-31",
                )
            ]
        )
        self.assertEqual(
            analyze_python_solid(src, "src/server.py", active_rules, today_iso="2026-12-14"),
            [],
        )

        expired_rules = ProjectRules(
            exceptions=[
                RuleException(
                    rule=RULE_SRP_MAX_PARAMS,
                    files=["src/server.py"],
                    reason="Temp exception",
                    expires="2025-01-01",
                )
            ]
        )
        exp_findings = analyze_python_solid(
            src, "src/server.py", expired_rules, today_iso="2026-12-14"
        )
        self.assertEqual(len(exp_findings), 1)
        self.assertEqual(exp_findings[0].severity, Severity.ERROR)
        self.assertIn("Expired exception", exp_findings[0].rule_broken)


class TestSolidConfigAndReportPresentation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = Path(self.tmp.name) / "demo_solid"
        (self.proj / "src" / "core").mkdir(parents=True)
        (self.proj / "src" / "use_cases").mkdir(parents=True)
        (self.proj / "src" / "infrastructure").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_toml_solid_overrides_and_validation(self):
        (self.proj / "devassistant.toml").write_text(
            "version = 1\n"
            "preset = 'hexagonal-python'\n\n"
            "[solid]\n"
            "enabled = true\n"
            "max_function_lines = 50\n"
            "max_params = 4\n"
            "max_class_lines = 200\n"
            "max_elif_branches = 3\n"
            "setattr_severity = 'WARNING'\n",
            encoding="utf-8",
        )
        loader = TomlProjectConfigLoader()
        rules = loader.load(self.proj, ["hexagonal"], "python_generic")
        self.assertEqual(rules.solid.max_function_lines, 50)
        self.assertEqual(rules.solid.max_params, 4)
        self.assertEqual(rules.solid.max_class_lines, 200)
        self.assertEqual(rules.solid.max_elif_branches, 3)
        self.assertEqual(rules.solid.setattr_severity, Severity.WARNING)

        # Invalid int value raises ConfigError
        (self.proj / "devassistant.toml").write_text(
            "[solid]\nmax_params = 'not-an-int'\n", encoding="utf-8"
        )
        with self.assertRaises(ConfigError):
            loader.load(self.proj, ["hexagonal"], "python_generic")

    def test_audit_report_separates_errors_and_warnings_with_recommendations_and_sarif(self):
        # 1 ERROR (setattr in use_cases) + 1 WARNING (OCP dispatcher in core)
        (self.proj / "src" / "use_cases" / "bad_uc.py").write_text(
            "def run(adapter):\n"
            "    setattr(adapter, 'model', 'gpt-4o')\n",
            encoding="utf-8",
        )
        (self.proj / "src" / "core" / "dispatch.py").write_text(
            "def pick(kind: str):\n"
            "    if kind == 'a': return 1\n"
            "    elif kind == 'b': return 2\n"
            "    elif kind == 'c': return 3\n"
            "    elif kind == 'd': return 4\n"
            "    return 0\n",
            encoding="utf-8",
        )

        scanner = FileSystemProjectScanner()
        report = scanner.audit_architecture(str(self.proj))
        self.assertFalse(report.is_compliant)

        md = render_audit_report(report)
        self.assertIn("## ❌ Errores Bloqueantes (`ERROR` — 1)", md)
        self.assertIn("## ⚠️ Advertencias de Deuda Técnica (`WARNING` — 1)", md)
        self.assertIn("`src/use_cases/bad_uc.py:2`", md)
        self.assertIn("`src/core/dispatch.py:2`", md)
        self.assertIn("**Recomendación:**", md)

        # Ensure ERROR section appears before WARNING section
        self.assertLess(
            md.index("## ❌ Errores Bloqueantes"),
            md.index("## ⚠️ Advertencias de Deuda Técnica"),
        )

        # SARIF includes both findings and recommendations
        sarif_doc = json.loads(format_audit_sarif(report))
        results = sarif_doc["runs"][0]["results"]
        rule_ids = {r["ruleId"] for r in results}
        self.assertIn(RULE_ENCAPSULATION_NO_SETATTR, rule_ids)
        self.assertIn(RULE_OCP_ELIF_DISPATCHER, rule_ids)
        self.assertTrue(all("Recommendation:" in r["message"]["text"] for r in results))

        # ProjectTools integration works cleanly
        tools = ProjectTools(scanner=scanner, default_workspace=str(self.proj.parent))
        tool_md = tools.audit_project_architecture("demo_solid")
        self.assertIn("Errores Bloqueantes", tool_md)
        self.assertIn("Advertencias de Deuda Técnica", tool_md)


if __name__ == "__main__":
    unittest.main()
