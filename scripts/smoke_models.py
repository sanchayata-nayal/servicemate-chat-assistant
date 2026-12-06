"""Make a single synthetic extraction call. Live providers require an explicit flag."""
import argparse
import json
from pathlib import Path

from servicemate.config import model_config
from servicemate.event_log import EventLogger
from servicemate.llm import build_model
from servicemate.llm.base import ModelCallError, ModelRequest, call_model
from servicemate.llm.mock import MockModel

EXPECTED = {
    "intent": "book_room", "seats": 4, "date": "2026-12-15",
    "start_time": "15:00", "end_time": "15:30",
}
SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "integer" if k == "seats" else "string"} for k in EXPECTED},
    "required": list(EXPECTED),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["mock", "gemini", "cloudflare"], default="mock")
    parser.add_argument("--malformed", action="store_true")
    parser.add_argument("--out", default="logs", type=Path)
    args = parser.parse_args()
    if args.malformed and args.provider != "mock":
        parser.error("--malformed requires the mock")
    model = (
        MockModel(["{" if args.malformed else json.dumps(EXPECTED)])
        if args.provider == "mock" else build_model(model_config(args.provider))
    )
    log = EventLogger(args.out / "smoke.jsonl")
    log.path = args.out / f"{log.run_id}-smoke-{args.provider}.jsonl"
    request = ModelRequest(
        "Return only one JSON object with keys intent, seats, date, start_time, end_time. "
        "Use book_room and convert the times to HH:MM in IST.",
        "Book a room for four people on 15 December 2026 from 3 pm to 3:30 pm IST.",
        SCHEMA,
        reasoning="low" if args.provider != "mock" else None,
    )
    status = "pass"
    try:
        reply = call_model(model, request, logger=log, case_id="U01", purpose="smoke")
        if json.loads(reply.text) != EXPECTED:
            status = "unexpected_fields"
    except json.JSONDecodeError:
        status = "invalid_json"
    except ModelCallError as exc:
        status = exc.code
    log.write("smoke_result", case_id="U01", outcome=status)
    print(f"{args.provider}: {status} ({log.run_id})")
    print(log.path)
    return int(status != ("invalid_json" if args.malformed else "pass"))


if __name__ == "__main__":
    raise SystemExit(main())
