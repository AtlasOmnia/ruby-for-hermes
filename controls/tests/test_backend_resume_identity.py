"""Two clients, one dashboard process; separate real Ruby children."""
import pytest

URL = "/api/plugins/ruby-controls/control"


@pytest.mark.parametrize("change", ["same", "stop", "absent", "operator"])
def test_delayed_resume_is_consumed_without_lifting_successor(host, ruby_ws, monkeypatch, change):
    client, auth = host
    monkeypatch.setenv("RUBY_NOW", "2026-11-23T10:00:00-05:00")

    def review(action):
        body = {"action": action, "target_profile": "ruby"}
        res = client.post(URL + "/intent", headers=auth, json=body)
        assert res.status_code == 200, res.text
        return dict(body, intent=res.json()["intent"])

    def commit(body):
        return client.post(URL, headers=auth, json=body)

    hold = ruby_ws / "HOLD"
    if change != "absent":
        assert commit(review("pause_1h")).json()["outcome"] == "hold_set"
    delayed = review("resume")
    if change == "same":
        original = hold.read_bytes()
        assert commit(review("resume")).json()["outcome"] == "lifted"
        assert commit(review("pause_1h")).json()["outcome"] == "hold_set"
        assert hold.read_bytes() == original
    elif change == "operator":
        hold.write_text("operator hold\n")
    else:
        assert commit(review("stop_today")).json()["stop"] is True
    before = hold.read_bytes()
    stale = commit(delayed)
    assert stale.status_code == 409 and stale.json()["code"] == "stale_revision"
    assert hold.read_bytes() == before
    assert commit(delayed).json()["code"] == "intent_invalid"
    result = commit(review("resume")).json()
    if change == "operator":
        assert result["outcome"] == "refused" and hold.read_bytes() == before
    else:
        assert result["outcome"] == "lifted" and not hold.exists()
