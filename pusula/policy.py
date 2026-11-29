"""Versioned mandatory acceptance rules. Workers never decide acceptance."""

from dataclasses import dataclass

REQUIRED = {
    "analysis": ("OUTPUT-001", "DATA-001", "EVIDENCE-001"),
    "review": ("OUTPUT-001", "REVIEW-001"),
    "product_plan": ("OUTPUT-001", "EVIDENCE-001", "PLAN-001"),
    "product_review": ("OUTPUT-001", "REVIEW-001"),
    "development": ("OUTPUT-001", "SOURCE-001", "TEST-001", "POLICY-001"),
}


@dataclass(frozen=True)
class GateResult:
    rule_id: str
    passed: bool
    detail: str

    def __post_init__(self):
        if not isinstance(self.rule_id, str) or not isinstance(self.detail, str):
            raise ValueError("Gate rule and detail must be text")
        if type(self.passed) is not bool:
            raise ValueError("Gate verdict must be a real boolean")


def make_policy(kind, **overrides):
    if kind not in REQUIRED:
        raise ValueError(f"Unknown task kind: {kind}")
    result = {"version": 1, "required_rules": list(REQUIRED[kind]), "max_attempts": 3}
    result.update(overrides)
    validate_policy(kind, result)
    return result


def validate_policy(kind, policy):
    if kind not in REQUIRED or not isinstance(policy, dict):
        raise ValueError("Unknown policy kind")
    if set(policy) != {"version", "required_rules", "max_attempts"} or policy["version"] != 1:
        raise ValueError("Unsupported policy schema")
    rules = policy["required_rules"]
    if not isinstance(rules, list) or any(not isinstance(r, str) for r in rules):
        raise ValueError("required_rules must be a list of known rule IDs")
    if len(set(rules)) != len(rules) or set(rules) != set(REQUIRED[kind]):
        raise ValueError("Mandatory rules cannot be removed; unknown rules require an implemented validator")
    if type(policy["max_attempts"]) is not int or not 1 <= policy["max_attempts"] <= 3:
        raise ValueError("max_attempts must be between 1 and 3")


def evaluate_gates(policy, gates):
    seen, errors = {}, []
    for gate in gates:
        if not isinstance(gate, GateResult):
            errors.append("Untrusted gate shape")
            continue
        if gate.rule_id in seen:
            errors.append(f"Duplicate gate: {gate.rule_id}")
        seen[gate.rule_id] = gate
        if gate.rule_id not in policy["required_rules"]:
            errors.append(f"Unknown gate: {gate.rule_id}")
        if not gate.passed:
            errors.append(f"{gate.rule_id}: {gate.detail}")
    for required in policy["required_rules"]:
        if required not in seen:
            errors.append(f"Missing gate: {required}")
    return not errors, errors
