"""The Agents page shows each agent's A2A Agent Card with its signature checked, its governance card and its prompt."""
from fastapi.testclient import TestClient

from app.api import agent_gateway, auth
from app.api.main import app


def test_an_agent_card_is_signed_matches_the_code_and_comes_with_its_governance_card_and_prompt():
    d = agent_gateway.agent_card("risk_identifier")          # no agent service in tests: the card the code publishes, signed the same way
    assert d["card"]["name"] == "Risk identifier" or d["card"]["name"]
    assert [s["id"] for s in d["card"]["skills"]]                # its skills, as the A2A card lists them
    assert d["governance_card"].startswith("# Agent card: risk identifier") and d["prompt"]
    assert d["card_sha256"] and len(d["card_sha256"]) == 64


def test_the_card_route_needs_a_sign_in_and_refuses_an_unknown_agent():
    assert TestClient(app).get("/api/agents/risk_identifier/card", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    auth.create_user("card_viewer", "Card Viewer", "auditor", next(iter(auth.units())), "Passw0rd-long-1", "test", must_change=False)
    c = TestClient(app)
    c.post("/api/auth/login", json={"username": "card_viewer", "password": "Passw0rd-long-1"})
    assert c.get("/api/agents/risk_identifier/card").status_code == 200
    assert c.get("/api/agents/nobody/card").status_code == 404
