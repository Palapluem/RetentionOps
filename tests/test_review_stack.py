from scripts import review_stack


def test_stack_groups_same_heads_without_assuming_clean_means_in_history(monkeypatch):
    head, parent, unknown = (letter * 40 for letter in "abc")
    monkeypatch.setattr(
        review_stack,
        "_git",
        lambda command, arg: f"{head}\n{parent}" if command == "rev-list" else "true",
    )
    pulls = [
        {"number": n, "headRefOid": oid, "mergeStateStatus": "CLEAN"}
        for n, oid in enumerate([head, parent, parent, unknown], 1)
    ]
    result = review_stack.coverage(pulls[::-1], head)
    assert result["not_proven"] == [4]
    assert result["shared_heads"] == [[2, 3]]
    assert result["shallow"]
