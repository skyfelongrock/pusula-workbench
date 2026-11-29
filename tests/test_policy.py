import unittest

from pusula.policy import GateResult, evaluate_gates, make_policy, validate_policy


class PolicyTests(unittest.TestCase):
    def test_new_projects_inherit_required_test_gate(self):
        first, second = make_policy("development"), make_policy("development")
        first["required_rules"].remove("TEST-001")
        with self.assertRaises(ValueError):
            validate_policy("development", first)
        self.assertIn("TEST-001", second["required_rules"])

    def test_unknown_rule_blocks_instead_of_being_silently_ignored(self):
        policy = make_policy("analysis")
        policy["required_rules"].append("UNKNOWN-123")
        with self.assertRaises(ValueError):
            validate_policy("analysis", policy)

    def test_failed_or_missing_or_duplicate_gate_is_not_pass(self):
        policy = make_policy("analysis")
        good = [GateResult(r, True, "ok") for r in policy["required_rules"]]
        self.assertTrue(evaluate_gates(policy, good)[0])
        self.assertFalse(evaluate_gates(policy, good[:-1])[0])
        self.assertFalse(evaluate_gates(policy, good + good[:1])[0])
        good[0] = GateResult(good[0].rule_id, False, "missing evidence")
        self.assertFalse(evaluate_gates(policy, good)[0])

    def test_false_like_strings_cannot_be_truthy_passes(self):
        with self.assertRaises(ValueError):
            GateResult("TEST-001", "false", "not a boolean")

    def test_gate_id_and_detail_must_be_serializable_text(self):
        for rule, detail in (([], "reason"), ("TEST-001", object())):
            with self.assertRaises(ValueError):
                GateResult(rule, True, detail)

    def test_policy_cannot_create_infinite_repair_budget(self):
        policy = make_policy("analysis")
        policy["max_attempts"] = 0
        with self.assertRaises(ValueError):
            validate_policy("analysis", policy)


if __name__ == "__main__":
    unittest.main()
