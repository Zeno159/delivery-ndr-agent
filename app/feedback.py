"""Rate once per conversation. Process small tenant-isolated batches outside the request."""

import asyncio
import json
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from .db import Case, Feedback, Shipment

# Only these categories and numbers can leave the server. Never send raw reviews.
CUES = {
    "slow": r"slow|lag|delay|waited|timeout|late|धीम|देर|தாமத|மெதுவ",
    "no_reply": r"no (reply|response|answer)|didn.t reply|silent|unresponsive|जवाब नहीं|பதில் இல்லை",
    "language": r"language|tamil|hindi|translation|भाषा|மொழி",
    "address": r"address|landmark|pincode|pin code|पता|முகவரி",
    "payment": r"prepaid|payment|upi|भुगतान|பணம்",
    "duplicate": r"duplicate|twice|double|दो बार|இருமுறை",
    "interface": r"button|freeze|crash|broken|blank|error|stuck|बटन|பொத்தான்",
    "positive": r"\b(great|helpful|good|easy|fast|excellent|perfect|quick|thanks|accha)\b|अच्छ|धन्यवाद|நன்றி|நன்றாக",
    "negative": r"not (good|helpful|work)|bad|wrong|terrible|failed|poor|useless|problem|doesn.t work|bug|issue|बेकार|गलत|खराब|மோச|தவற",
}


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index: int
    sentiment: Literal["positive", "neutral", "negative"]
    issue: Literal[
        "none",
        "slow",
        "no_reply",
        "language",
        "address",
        "payment",
        "duplicate",
        "interface",
        "other",
    ]


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    labels: list[Label]


def signals(text):
    return [key for key, pattern in CUES.items() if re.search(pattern, text, re.IGNORECASE)]


def local(index, stars, cues):
    negative = any(c in cues for c in ("negative", "no_reply", "slow", "duplicate"))
    sentiment = (
        "negative"
        if negative
        else "positive"
        if "positive" in cues
        else "neutral"
        if stars == 3
        else "positive"
        if stars > 3
        else "negative"
    )
    issue = (
        next((k for k in cues if k not in ("positive", "negative")), "other")
        if negative or stars < 3
        else "none"
    )
    return Label(index=index, sentiment=sentiment, issue=issue)


async def groq_batch(items):
    from groq import AsyncGroq

    async with AsyncGroq(api_key=os.environ["GROQ_API_KEY"], max_retries=0, timeout=5) as client:
        response = await client.chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
            temperature=0,
            max_completion_tokens=1500,
            messages=[
                {
                    "role": "system",
                    "content": "Label each anonymous rating and cue list once by index. Infer sentiment and a possible issue, or none. Never infer a defect from a topic alone.",
                },
                {"role": "user", "content": json.dumps(items)},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "feedback",
                    "strict": True,
                    "schema": Batch.model_json_schema(),
                },
            },
        )
        labels = Batch.model_validate_json(response.choices[0].message.content).labels
    if sorted(x.index for x in labels) != list(range(len(items))):
        raise ValueError()
    return sorted(labels, key=lambda x: x.index)


async def process(db, vault, now=None):
    now = now or datetime.now(UTC)
    async with db.begin() as s:
        # A short, durable lease keeps overlapping worker wakes from double billing.
        due = (
            select(Feedback, Shipment.tenant)
            .join(Case, Case.id == Feedback.case)
            .join(Shipment)
            .where(Feedback.source.is_(None), Feedback.due <= now)
            .order_by(Feedback.created)
        )
        tenant = await s.scalar(
            due.with_only_columns(Shipment.tenant, maintain_column_froms=True).limit(1)
        )
        if not tenant:
            return 0
        rows = (
            await s.scalars(
                due.where(Shipment.tenant == tenant)
                .limit(12)
                .with_for_update(of=Feedback, skip_locked=True)
            )
        ).all()
        if not rows:
            return 0
        lease = now + timedelta(minutes=2)
        for r in rows:
            r.due = lease
    items = [
        {"index": i, "stars": r.stars, "cues": signals(vault.open(r.comment))}
        for i, r in enumerate(rows)
    ]
    labels = [local(**item) for item in items]
    source = "local"
    if (
        len(items) > 1
        and not tenant.startswith("demo:")
        and os.getenv("MODEL_ENABLED") == "true"
        and os.getenv("FEEDBACK_BATCH_LLM") == "true"
        and os.getenv("GROQ_API_KEY")
    ):
        try:
            async with asyncio.timeout(6):
                labels = await groq_batch(items)
                source = "groq"
        except Exception:  # noqa: BLE001 - only use local labels if the provider fails
            source = "fallback"
    async with db.begin() as s:
        results = {r.case: label for r, label in zip(rows, labels, strict=True)}
        for row in await s.scalars(
            select(Feedback)
            .where(Feedback.case.in_(results), Feedback.source.is_(None), Feedback.due == lease)
            .with_for_update()
        ):
            label = results[row.case]
            row.sentiment, row.issue, row.source = label.sentiment, label.issue, source
    return len(rows)
