"""Compliance as approved data: the controls, their evidence and their links to framework articles live in the database as versions nobody can edit;
a change is a request a second compliance owner approves; each day's status is kept so a change has a date; document-only proof is checked live."""
import pytest
import sqlalchemy as sa

from app.api import approvals, auth, compliance
from app.db import engine as dbe


def _admin(name):
    if auth.get_user(name) is None:
        auth.create_user(name, name.replace("_", " ").title(), "admin", next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    return auth.get_user(name) | {"username": name}


NEW = {"stage": "Export", "name": "Exports name their purpose", "rule": "Every export records why it was made and for whom",
       "owner": "Officers", "evidence": [{"type": "live", "check": "audit_chain"}], "frameworks": {"eu": ["Art. 12"], "iso": []}}


def test_a_control_added_by_one_owner_is_in_force_only_after_another_approves():
    a, b = _admin("compliance_a"), _admin("compliance_b")
    v0 = compliance.controls()["rulebook_version"]
    res = compliance.propose_control("X9", NEW, "Exports must carry their purpose for the audit", a)
    assert res["status"] == "pending" and "X9" not in {c["id"] for c in compliance.controls()["controls"]}
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(res["id"], a, True)                                          # not by the person who asked
    approvals.decide(res["id"], b, True, "agreed")
    book = compliance.controls()
    assert book["rulebook_version"] == v0 + 1 and book["set_by"] == a["username"] and book["decision_ref"] == f"approval request {res['id']}"
    x9 = next(c for c in compliance.register()["controls"] if c["id"] == "X9")
    assert x9["frameworks"] == {"eu": ["Art. 12"]} and x9["status"] == "met"
    eu = next(f for f in compliance.register()["frameworks"] if f["key"] == "eu")
    assert "X9" in next(r for r in eu["requirements"] if r["id"] == "Art. 12")["controls"]   # the article now counts it
    with dbe.tx() as c:
        assert dbe.one(c, "SELECT count(*) AS n FROM gov.decisions WHERE kind = 'control' AND detail->>'control' = 'X9'")["n"] == 1
    approvals.decide(compliance.propose_control("X9", None, "Folded into F3", a)["id"], b, True)
    assert "X9" not in {c["id"] for c in compliance.controls()["controls"]}
    with pytest.raises(sa.exc.DBAPIError):                                           # every version is kept
        with dbe.tx() as c:
            c.execute(sa.text("DELETE FROM gov.rulebook WHERE part = 'controls'"))


@pytest.mark.parametrize("bad, words", [({**NEW, "frameworks": {"eu": ["Art. 99"]}}, "no article"),
                                         ({**NEW, "evidence": [{"type": "live", "check": "nothing_like_this"}]}, "unknown live check"),
                                         ({**NEW, "evidence": [{"type": "test", "ref": "tests/test_rulebook.py::test_missing"}]}, "does not exist"),
                                         ({**NEW, "owner": "Somebody"}, "the owner is one of"),
                                         ({**NEW, "evidence": []}, "at least one")])
def test_a_control_is_checked_against_the_frameworks_and_the_evidence_catalogue(bad, words):
    with pytest.raises(compliance.ControlError, match=words):
        compliance.validate_control({**bad, "id": "X8"})


def test_the_status_is_kept_once_a_day():
    first = compliance.snapshot()
    assert compliance.snapshot() is None                                              # once a day
    h = compliance.history()
    assert h["days"][-1]["counts"] == first if first else h["days"]
    assert {r["part"] for r in h["rulebook"]} == {"controls", "frameworks"}


def test_documents_and_roles_are_checked_live_not_only_for_existing():
    by = {c["id"]: c for c in compliance.register()["controls"]}
    g3 = by["G3"]
    assert [e["type"] for e in g3["evidence"]] == ["document", "live"] and not g3["weak"]
    roles = next(e for e in g3["evidence"] if e["type"] == "live")
    assert roles["status"] == "ok" and "none both manages accounts and reviews" in roles["detail"]
    doc = next(e for e in g3["evidence"] if e["type"] == "document")
    assert ("no open placeholders" in doc["detail"]) if doc["status"] == "ok" else ("placeholder" in doc["detail"])   # roles.md is filled in since 28 December
    assert by["AI6"]["evidence"][0]["check"] == "agent_cards_complete" and by["AI6"]["status"] == "met"
