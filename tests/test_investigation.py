from uuid import uuid4
from saga.investigation import graph, select_evidence, review


def test_budget_preserves_whole_evidence_and_rejects_excluded_citation():
    kept, excluded = str(uuid4()), str(uuid4())
    selected = select_evidence({"evidence":[{"id":kept},{"id":excluded,"content":"x"*16000}]})
    assert selected == {"submitted":[{"id":kept}]}
    for ids in ([],[excluded]):
        assert review(dict(selected,diagnosis={"evidence_ids":ids}))["diagnosis"] is None


def test_empty_graph_abstains_without_provider():
    result = graph().invoke({"evidence":[]})
    assert result["error"] == "insufficient evidence"
    assert result["diagnosis"] is None
