import copy
import json
import tempfile
import unittest
from pathlib import Path

from tools import project_standard, role_standard

ROOT = Path(__file__).resolve().parents[2]


class RoleStandardTests(unittest.TestCase):
    def test_levels_roles_teams_and_model_policy_are_consistent(self):
        doc = role_standard.role_standard()
        self.assertEqual(role_standard.validate_role_standard(doc), [])
        self.assertEqual([x["id"] for x in doc["responsibility_levels"]], ["L1", "L2", "L3"])
        ids = [r["id"] for r in doc["role_library"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 30)
        for role_id in ("independent-reviewer", "merge-owner", "release-acceptance-owner",
                        "backend-engineer", "test-engineer", "knowledge-engineer"):
            self.assertIn(role_id, ids)
        self.assertTrue({r["model_policy_profile"] for r in doc["role_library"]} <=
                        set(doc["model_policy"]["profiles"]))
        self.assertEqual(len(doc["team_profiles"]), 5)
        self.assertEqual(doc["model_policy"]["status"], "TARGET_POLICY_UNQUALIFIED")
        self.assertEqual(len(doc["lifecycle"]), 15)
        self.assertEqual(len(doc["separation_of_duties"]), 9)
        routing = {row["task_class"]: row for row in doc["model_policy"]["task_routing"]}
        self.assertEqual(routing["bug-fix"]["profile"], "execution")
        self.assertEqual(routing["code-review"]["level"], "L2")
        self.assertEqual(routing["architecture-design"]["level"], "L3")
        self.assertEqual(routing["sql-migration-review"]["risk_escalation"], "L3")
        self.assertTrue(all(r["runtime"]["preferred"] == "opencode" for r in doc["role_library"]))
        self.assertTrue(all(r["acceptance"]["exact_candidate_sha"] is True for r in doc["role_library"]))
        teams = {team["id"]: team for team in doc["team_profiles"]}
        self.assertEqual(set(teams), {"small-fix", "backend-engineering", "feature-delivery",
                                      "financial-release", "research"})
        for team in doc["team_profiles"]:
            for state in team["roles"].values():
                self.assertIn(state, {"required", "conditional", "optional"})
        for role in doc["role_library"]:
            if role["escalation_level"]:
                self.assertLess(
                    role_standard.LEVEL_ORDER[role["responsibility_level"]],
                    role_standard.LEVEL_ORDER[role["escalation_level"]],
                )

    def test_generated_roles_file_preserves_project_roles_and_adds_v8(self):
        doc = json.loads((ROOT / "agents" / "roles.json").read_text())
        self.assertEqual(doc["schema"], project_standard.ROLES_SCHEMA)
        self.assertEqual(len(doc["roles"]), 9)
        self.assertEqual([r["id"] for r in doc["roles"]], list(project_standard.ROLE_IDS))
        self.assertEqual(doc, project_standard._roles_document(doc["profile"]))
        self.assertEqual(doc["role_standard_schema"], role_standard.SCHEMA)
        self.assertEqual(doc["role_library"], list(role_standard.ROLE_LIBRARY))
        self.assertEqual(role_standard.validate_role_standard(doc), [])

    def test_model_registry_is_target_only(self):
        reg = json.loads((ROOT / "agents" / "model-registry.json").read_text())
        self.assertEqual(reg, role_standard.model_registry())
        self.assertEqual(reg["schema"], role_standard.MODEL_REGISTRY_SCHEMA)
        self.assertEqual(reg["status"], "TARGET_UNQUALIFIED")
        self.assertEqual(set(reg["profiles"]),
                         {"efficient-coding", "balanced-reasoning", "long-context", "frontier-reasoning"})
        for profile in reg["profiles"].values():
            self.assertTrue(all(c["qualification"] == "TARGET_UNQUALIFIED"
                                for c in profile["candidates"]))
        self.assertEqual(role_standard.validate_model_registry(reg), [])

    def test_invalid_team_profile_policy_and_registry_are_rejected(self):
        doc = role_standard.role_standard()
        doc["team_profiles"][0]["roles"]["not-a-role"] = "required"
        doc["role_library"][0]["model_policy_profile"] = "not-a-profile"
        doc["model_policy"]["profiles"]["execution"]["level"] = "L3"
        doc["model_policy"]["task_routing"][0]["profile"] = "not-a-profile"
        errors = role_standard.validate_role_standard(doc)
        self.assertTrue(any("unknown role" in e for e in errors))
        self.assertTrue(any("unknown model profile" in e for e in errors))
        self.assertTrue(any("does not match profile" in e for e in errors))
        self.assertTrue(any("unknown model profile" in e for e in errors))

        reg = copy.deepcopy(role_standard.model_registry())
        reg["profiles"]["efficient-coding"]["candidates"][0]["qualification"] = "QUALIFIED"
        reg["profiles"]["balanced-reasoning"]["level"] = "L3"
        reg_errors = role_standard.validate_model_registry(reg)
        self.assertTrue(any("qualification" in e for e in reg_errors))
        self.assertTrue(any("level mismatch" in e for e in reg_errors))

    def test_project_standard_generates_and_guards_single_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "service"
            project_standard.init_project(target, project_id="single-source", profile="utility")
            self.assertTrue((target / "agents/model-registry.json").is_file())
            validation = project_standard.validate_project(target)
            self.assertEqual(validation["status"], "PASS", validation["findings"])
            self.assertEqual(validation["references"]["model_registry"]["status"], "TARGET_UNQUALIFIED")

            roles_path = target / "agents/roles.json"
            original_roles = roles_path.read_text(encoding="utf-8")
            edited = json.loads(original_roles)
            edited["role_library"][0]["title"] = "Independently edited title"
            roles_path.write_text(json.dumps(edited, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            drift = project_standard.validate_project(target)
            self.assertEqual(drift["status"], "FAIL")
            self.assertIn("ROLES_PROFILE_DRIFT", {item["code"] for item in drift["findings"]})

            roles_path.write_text(original_roles, encoding="utf-8")
            registry_path = target / "agents/model-registry.json"
            original_registry = registry_path.read_text(encoding="utf-8")
            edited_registry = json.loads(original_registry)
            edited_registry["status"] = "QUALIFIED"
            registry_path.write_text(json.dumps(edited_registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            drift = project_standard.validate_project(target)
            self.assertEqual(drift["status"], "FAIL")
            codes = {item["code"] for item in drift["findings"]}
            self.assertIn("MODEL_REGISTRY_DRIFT", codes)
            self.assertIn("MODEL_REGISTRY_INVALID", codes)


if __name__ == "__main__":
    unittest.main()
