"""Run with python examples/openai_client.py [agent] from the project directory."""

import os
import sys
import uuid

from dotenv import dotenv_values
from openai import OpenAI

key = os.getenv("PAA_API_KEY") or dotenv_values(".env", interpolate=False)["PAA_API_KEY"]
agent = sys.argv[1] if len(sys.argv) > 1 else "demo"
with OpenAI(base_url="http://127.0.0.1:8787/v1", api_key=key, timeout=200, max_retries=0) as client:
    response = client.chat.completions.create(
        model=agent,
        messages=[{"role": "user", "content": "Reply with hello. Take no other action."}],
        extra_headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    print(response.choices[0].message.content)
