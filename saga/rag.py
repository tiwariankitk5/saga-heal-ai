import os
import hashlib
from uuid import uuid4
from sqlalchemy import text
from saga.db import transaction


def embed(texts: list[str]) -> list[list[float]]:
    from openai import OpenAI
    client=OpenAI(timeout=20,max_retries=1)
    response=client.embeddings.create(model=os.getenv('EMBEDDING_MODEL','text-embedding-3-small'),input=texts,dimensions=1536)
    return [item.embedding for item in sorted(response.data,key=lambda item:item.index)]


def split_text(content: str, size=1200, overlap=150):
    if not 0 <= overlap < size or size > 5000:
        raise ValueError('invalid chunk configuration')
    return [content[i:i+size] for i in range(0,len(content),size-overlap) if content[i:i+size].strip()]


def parse_document(raw: bytes, extension: str) -> str:
    if not raw or len(raw)>5_000_000:
        raise ValueError('file size limit')
    if extension in {'.txt','.md'}:
        content=raw.decode('utf-8')
    elif extension=='.pdf':
        from pypdf import PdfReader
        from io import BytesIO
        reader=PdfReader(BytesIO(raw))
        if len(reader.pages)>100:
            raise ValueError('page limit')
        content='\n'.join(page.extract_text() or '' for page in reader.pages)
    else:
        raise ValueError('unsupported format')
    if not content.strip() or len(content)>300_000:
        raise ValueError('empty or excessive extracted content')
    return content


def ingest(tenant, raw: bytes, extension: str):
    # Caller must authorize and execute in an isolated ingestion worker.
    import json
    content = parse_document(raw, extension)
    doc = uuid4()
    model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
    with transaction("control", tenant) as db:
        db.execute(text("INSERT INTO documents(id,tenant_id,state,data) VALUES(:id,:t,'indexed',CAST(:d AS jsonb))"),
                   {"id": doc, "t": tenant, "d": json.dumps({"sha256": hashlib.sha256(raw).hexdigest(), "model": model})})
        insert_chunks(db, tenant, doc, content)
    return doc


def insert_chunks(db, tenant, document, content):
    chunks = split_text(content)
    model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
    for offset in range(0, len(chunks), 32):
        batch = chunks[offset:offset + 32]
        for chunk, vector in zip(batch, embed(batch), strict=True):
            db.execute(text("INSERT INTO chunks(id,tenant_id,document_id,content,embedding,model) "
                            "VALUES(:id,:t,:d,:c,CAST(:v AS vector),:m)"),
                       {"id": uuid4(), "t": tenant, "d": document, "c": chunk, "v": str(vector), "m": model})


def retrieve(tenant, query: str, k=5):
    if not 1<=k<=20 or not 1<=len(query)<=2000:
        raise ValueError('invalid query')
    v=embed([query])[0]; model=os.getenv('EMBEDDING_MODEL','text-embedding-3-small')
    with transaction('control',tenant) as db:
        args={'t':tenant,'v':str(v),'q':query,'m':model,'n':min(50,k*4)}
        base="FROM chunks c JOIN documents d ON d.id=c.document_id AND d.tenant_id=c.tenant_id WHERE c.tenant_id=:t AND d.state='indexed' AND c.model=:m"
        a=db.execute(text('SELECT c.id,c.content,c.document_id '+base+' ORDER BY c.embedding <=> CAST(:v AS vector) LIMIT :n'),args).mappings().all()
        b=db.execute(text("SELECT c.id,c.content,c.document_id "+base+" AND to_tsvector('english',c.content) @@ plainto_tsquery('english',:q) ORDER BY ts_rank(to_tsvector('english',c.content),plainto_tsquery('english',:q)) DESC LIMIT :n"),args).mappings().all()
        scores={}; records={}
        for ranking in (a,b):
            for i,row in enumerate(ranking,1):
                records[row['id']]=dict(row); scores[row['id']]=scores.get(row['id'],0)+1/(60+i)
        return [records[key] for key in sorted(scores,key=scores.get,reverse=True)[:k]]
