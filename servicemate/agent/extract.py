"""Load a versioned prompt, parse provider text and allow one format repair."""
from dataclasses import replace
from pathlib import Path
import json
import re

from pydantic import ValidationError

from servicemate.llm.base import ModelCallError, ModelRequest, call_model
from servicemate.memory.short_term import count_tokens
from servicemate.schemas.conversation import ExtractedTurn

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
CONTEXT_LIMIT = 3200
_REPAIR = ("\nThe previous reply did not match the contract. "
           "Re-read the employee message and emit only the requested JSON object.")


def parse_reply(text):
    text = text.strip()
    if fenced := re.fullmatch(r"(?s)\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", text, re.IGNORECASE):
        text = fenced.group(1)
    return ExtractedTurn.model_validate(json.loads(text))


def extract_turn(model, text, today, *, prompt_version="v1", max_output_tokens=1200, reasoning=None,
                 logger=None, case_id=None, session_id=None, attempts=2, prior_dialogue=""):
    system = (PROMPTS / f"system_{prompt_version}.txt").read_text(encoding="utf-8")
    payload = f"Session date (IST): {today.isoformat()}\nEmployee message:\n{text}"
    history = f"Earlier conversation:\n{prior_dialogue}\n\n" if prior_dialogue else ""
    system_tokens = count_tokens(system)
    message_tokens = count_tokens(payload)
    history_tokens = count_tokens(history)
    repair_tokens = count_tokens(_REPAIR) if attempts > 1 else 0
    estimate = system_tokens + history_tokens + message_tokens + repair_tokens + max_output_tokens
    if logger:
        logger.write(
            "context_budget", case_id=case_id, session_id=session_id, limit=CONTEXT_LIMIT,
            system_tokens=system_tokens, current_turn=message_tokens, history_tokens=history_tokens,
            reply_reserve=max_output_tokens, repair_reserve=repair_tokens,
            outcome="accepted" if estimate <= CONTEXT_LIMIT else "over_budget",
        )
    if estimate > CONTEXT_LIMIT:
        return None, "context_budget"
    request = ModelRequest(
        system, history + payload,
        prompt_version=prompt_version, max_output_tokens=max_output_tokens, reasoning=reasoning,
    )
    last_error = None
    for attempt in range(attempts):
        current = request if attempt == 0 else replace(request, system=request.system + _REPAIR)
        try:
            result = call_model(
                model, current, logger=logger, case_id=case_id, session_id=session_id,
                purpose="extract" if attempt == 0 else "extract_repair",
            )
            parsed = parse_reply(result.text)
            status = "ok"
        except ModelCallError as exc:
            return None, exc.code
        except json.JSONDecodeError:
            status = "invalid_json"
        except ValidationError:
            status = "invalid_schema"
        if logger:
            logger.write("model_validation", case_id=case_id, session_id=session_id,
                         attempt=attempt + 1, outcome=status)
        if status == "ok":
            return parsed, None
        last_error = status
    return None, last_error
