from saga.evaluation import precision_at_k, recall_at_k
from saga.rag import split_text

def test_metrics():
    assert precision_at_k(['a','b','c'],['a','b'],3)==2/3
    assert recall_at_k(['a','b','c'],['a','b'],3)==1

def test_chunking():
    assert split_text('abcdefghij',5,2)==['abcde','defgh','ghij','j']
