"""The building block of every agent output: a statement and the claims behind its numbers.

A statement is one sentence. Each number in it must be backed by a claim: the step id of the tool result it came from and the field path inside that
result. The gateway reads the value the tool server recorded at that path and refuses a draft in which any number matches no claim of its sentence.
"""

CLAIM = {
    "type": "object",
    "properties": {
        "step_id": {"type": "integer", "description": "step_id of the tool result the number comes from"},
        "field_path": {"type": "string", "description": "Path inside that tool result, for example result.structures.destroyed or result.alerts[0].severe_roof_m2"},
    },
    "required": ["step_id", "field_path"],
    "additionalProperties": False,
}

STATEMENT = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "claims": {"type": "array", "items": CLAIM}},
    "required": ["text", "claims"],
    "additionalProperties": False,
}


def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def statements(output, path: str = "") -> list:
    """Every statement in an output, with where it is: [(path, statement)]."""
    out = []
    if isinstance(output, dict):
        if set(output) >= {"text", "claims"} and isinstance(output.get("claims"), list):
            out.append((path, output))
        for k, v in output.items():
            if k not in ("text", "claims"):
                out.extend(statements(v, f"{path}.{k}" if path else k))
    elif isinstance(output, list):
        for i, v in enumerate(output):
            out.extend(statements(v, f"{path}[{i}]"))
    return out
