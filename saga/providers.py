"""Standard Gemini Developer API requests and an explicitly selectable OpenAI path."""
import json
import math
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

GEMINI_TEXT = "gemini-3.1-flash-lite"
GEMINI_VECTOR = "gemini-embedding-2"
DIMENSIONS = 1536


def provider(kind):
    name = os.getenv(kind+"_PROVIDER","gemini")
    if name == "openai" and os.getenv("ALLOW_PAID_AI") == "true":
        return name
    if name != "gemini":
        raise ValueError("selected provider is disabled by the spending policy")
    return name


def embedding_model():
    return GEMINI_VECTOR if provider("EMBEDDING") == "gemini" else os.getenv("OPENAI_EMBEDDING_MODEL","text-embedding-3-small")


def retry_delay(value, attempt):
    if not value:
        return 2 ** attempt
    try:
        return max(0,float(value))
    except ValueError:
        try:
            return max(0,(parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds())
        except (TypeError,ValueError):
            return 2 ** attempt


def gemini(method, payload):
    key = os.getenv("GEMINI_API_KEY")
    if not key or os.getenv("GEMINI_FREE_TIER_CONFIRMED") != "true":
        raise ValueError("configure an unbilled Gemini Free Tier project")
    url = "https://generativelanguage.googleapis.com/v1beta/models/"+method
    for attempt in range(2):
        try:
            response = httpx.post(url,headers={"x-goog-api-key":key},json=payload,timeout=20,follow_redirects=False)
        except httpx.TransportError:
            if attempt:
                raise RuntimeError("Gemini network unavailable") from None
            time.sleep(1)
            continue
        if response.status_code == 200:
            return response.json()
        if response.status_code not in {429,502,503,504}:
            import logging
            try:
                error = response.json().get("error", {})
                message = str(error.get("message", "")).lower()
                reasons = {d.get("reason") for d in error.get("details", []) if isinstance(d, dict) and isinstance(d.get("reason"), str)}
                category = "other"
                if "API_KEY_INVALID" in reasons or "api key not valid" in message or "api key expired" in message:
                    category = "invalid_api_key"
                elif "location" in message or "region" in message or "country" in message:
                    category = "location_restriction"
                elif "billing" in message or "free tier" in message:
                    category = "billing_restriction"
                elif "model" in message:
                    category = "model_or_request"
                elif "permission" in message or "denied" in message:
                    category = "permission_denied"
                logging.getLogger(__name__).warning("Gemini rejection: HTTP %s category=%s", response.status_code, category)
            except (ValueError, TypeError, AttributeError):
                pass
            raise RuntimeError(f"Gemini request rejected (HTTP {response.status_code})")
        delay = retry_delay(response.headers.get("retry-after"),attempt)
        if attempt or delay > 4:
            raise RuntimeError(f"Gemini request deferred (HTTP {response.status_code})")
        time.sleep(delay)


def vectors(texts, query=False):
    model = embedding_model()
    if provider("EMBEDDING") == "openai":
        from openai import OpenAI
        data = OpenAI(timeout=20,max_retries=1).embeddings.create(model=model,input=texts,dimensions=DIMENSIONS)
        result = [item.embedding for item in sorted(data.data,key=lambda x:x.index)]
    else:
        result = []
        for value in texts:
            content = ("task: search result | query: " if query else "title: operations runbook | text: ")+value
            if len(content.encode())>8192:
                raise ValueError("embedding input budget exceeded")
            response = gemini(model+":embedContent",{"content":{"parts":[{"text":content}]},"outputDimensionality":DIMENSIONS})
            result.append(response["embedding"]["values"])
    if len(result)!=len(texts) or any(len(v)!=DIMENSIONS or not all(math.isfinite(n) for n in v) or not any(v) for v in result):
        raise ValueError("invalid embedding response")
    return result


def structured_diagnosis(system, payload, schema):
    message = json.dumps(payload,default=str,ensure_ascii=False)
    if provider("LLM") == "openai":
        from openai import OpenAI
        response = OpenAI(timeout=20,max_retries=1).beta.chat.completions.parse(
            model=os.environ["OPENAI_MODEL"],messages=[{"role":"system","content":system},{"role":"user","content":message}],
            response_format=schema,max_completion_tokens=1200)
        return response.choices[0].message.parsed
    parts = [{"role":"user","parts":[{"text":message}]}]
    instruction = {"parts":[{"text":system}]}
    json_schema = schema.model_json_schema()
    # Enforce a conservative byte upper bound and the provider's measured input token limit.
    if len((system+message).encode())>24000:
        raise ValueError("investigation input budget exceeded")
    counted = gemini(GEMINI_TEXT+":countTokens",{"contents":[{"parts":[{"text":system+"\n"+message+"\n"+json.dumps(json_schema)}]}]})
    if counted["totalTokens"]>6000:
        raise ValueError("investigation token budget exceeded")
    data = gemini(GEMINI_TEXT+":generateContent",{"contents":parts,"systemInstruction":instruction,
        "generationConfig":{"responseMimeType":"application/json","responseJsonSchema":json_schema,
                            "maxOutputTokens":1200,"temperature":0.1}})
    candidate = data["candidates"][0]
    if candidate.get("finishReason") != "STOP":
        raise ValueError("incomplete diagnosis")
    return schema.model_validate_json("".join(p.get("text","") for p in candidate["content"]["parts"] if not p.get("thought")))
