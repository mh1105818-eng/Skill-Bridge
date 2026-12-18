import pytest

from app.services.scoring import effective_statuses, projected_score, score


def _items(cat, matched, weak, missing):
    return [(cat, "matched")] * matched + [(cat, "weak")] * weak + [(cat, "missing")] * missing


def test_plan_example_scores_66():
    items = _items("must", 5, 2, 1) + _items("nice", 1, 1, 2) + _items("domain", 3, 0, 2)
    result = score(items)
    assert result.categories["must"].points == pytest.approx(52.5)
    assert result.categories["nice"].points == pytest.approx(7.5)
    assert result.categories["domain"].points == pytest.approx(6)
    assert result.total == 66


def test_plan_example_projection_is_75():
    matches = (
        [{"skill": f"m{i}", "category": "must", "status": "matched"} for i in range(5)]
        + [{"skill": f"w{i}", "category": "must", "status": "weak"} for i in range(2)]
        + [{"skill": "x", "category": "must", "status": "missing"}]
        + [{"skill": "n1", "category": "nice", "status": "matched"},
           {"skill": "n2", "category": "nice", "status": "weak"},
           {"skill": "n3", "category": "nice", "status": "missing"},
           {"skill": "n4", "category": "nice", "status": "missing"}]
        + [{"skill": f"d{i}", "category": "domain", "status": "matched"} for i in range(3)]
        + [{"skill": f"e{i}", "category": "domain", "status": "missing"} for i in range(2)]
    )
    assert round(projected_score(matches, set())) == 75


def test_empty_category_weight_is_shared():
    # No domain keywords: must and nice split 100 as 70:20 -> 77.8 and 22.2
    result = score(_items("must", 1, 0, 0) + _items("nice", 1, 0, 0))
    assert result.total == 100
    assert result.categories["must"].weight == pytest.approx(77.78, abs=0.01)
    assert result.categories["nice"].weight == pytest.approx(22.22, abs=0.01)


def test_only_one_category():
    assert score(_items("nice", 1, 1, 0)).total == 75


def test_all_empty_is_zero():
    assert score([]).total == 0


def test_deterministic():
    items = _items("must", 3, 1, 2) + _items("domain", 1, 0, 1)
    assert score(items) == score(list(items))


def test_claim_turns_skill_matched():
    matches = [{"skill": "Docker", "category": "must", "status": "missing"}]
    assert score(effective_statuses(matches, set())).total == 0
    assert score(effective_statuses(matches, {"docker"})).total == 100


def test_rejects_unknown_values():
    with pytest.raises(ValueError):
        score([("bogus", "matched")])
    with pytest.raises(ValueError):
        score([("must", "great")])
