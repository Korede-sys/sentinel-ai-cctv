"""
Optional LLM-backed natural language understanding.

If ANTHROPIC_API_KEY (or OPENAI_API_KEY) is set in the environment, this module
uses that model to turn free-text search queries / alert rules into structured
filters with much better flexibility than the regex fallback.

If no key is set, every function here returns None and the caller (nlquery.py)
falls back to the heuristic parser, so the product works out of the box with
zero API keys and gets smarter the moment you add one.
"""
import os
import json

ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY")
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")

SYSTEM_PROMPT = """You convert a plain-English security-camera request into strict JSON.
Return ONLY JSON, no prose, matching this shape:
{
  "object_class": string or null,   // one of: person, car, truck, bicycle, motorcycle, dog, cat, bird, bus, null for any
  "zone": string or null,           // a named zone like "driveway", "front door", null for any
  "time_start": "HH:MM" or null,    // 24h clock, start of time window
  "time_end": "HH:MM" or null,      // 24h clock, end of time window
  "relative_days": integer or null, // e.g. 1 for "yesterday", 0 for "today", 7 for "last week", null if not relative
  "min_dwell_seconds": integer or null, // if the request implies lingering/loitering, else null
  "keywords": [string]              // any other descriptive keywords from the request
}
Known zone names will be supplied; map loosely-named places to the closest known zone when possible.
"""


def _try_anthropic(user_text, known_zones):
    if not ANTHROPIC_KEY:
        return None
    try:
        import anthropic
    except ImportError:
        return None
    try:
        client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
        msg = client.messages.create(
            model="claude-sonnet-5",
            max_tokens=300,
            system=SYSTEM_PROMPT + f"\nKnown zones: {known_zones}",
            messages=[{"role": "user", "content": user_text}],
        )
        text = msg.content[0].text
        return json.loads(text)
    except Exception:
        return None


def parse_with_llm(user_text, known_zones):
    """Returns a structured dict or None if no LLM is configured/available."""
    result = _try_anthropic(user_text, known_zones)
    if result is not None:
        return result
    # Space to add an OpenAI fallback the same way if OPENAI_KEY is set.
    return None
