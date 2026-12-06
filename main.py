"""Run the integrated ServiceMate assistant in a terminal."""
import argparse
from datetime import date, datetime
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from servicemate.agent.tool_runner import FaultPolicy
from servicemate.event_log import EventLogger
from servicemate.service import ConversationService, handle_turn


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--employee", default="EMP101")
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--resume", metavar="CONVERSATION_ID")
    parser.add_argument("--office-db", default=os.getenv("SERVICEMATE_DB"))
    parser.add_argument("--memory-db", default=os.getenv("SERVICEMATE_MEMORY_DB", "servicemate_memory.db"))
    parser.add_argument("--provider", choices=["mock", "gemini", "cloudflare"])
    parser.add_argument("--prompt", choices=["v1", "v2"], default="v1")
    parser.add_argument("--model-policy", action="store_true", help="Route policy questions through the model.")
    parser.add_argument("--mode", choices=["fixed", "react"], default="fixed")
    parser.add_argument("--failure-mode", choices=["off", "random", "once", "down"], default="random")
    args = parser.parse_args(argv)
    today = args.date or datetime.now(ZoneInfo("Asia/Kolkata")).date()
    log_dir = Path("logs/local")
    logger = EventLogger(log_dir / "cli.jsonl")
    logger.path = log_dir / f"{logger.run_id}-cli.jsonl"
    service = ConversationService(
        args.memory_db, args.office_db, provider=args.provider, logger=logger,
        direct_policy=not args.model_policy, prompt_version=args.prompt,
        mode=args.mode,
        fault_policy=FaultPolicy(mode=args.failure_mode),
    )
    try:
        if args.resume:
            conversation_id = args.resume
            messages = service.transcript(args.employee, conversation_id)
            if not messages:
                parser.error("No saved conversation for this employee and ID.")
            print(f"Assistant: {messages[-1]['content']}")
        else:
            conversation_id, greeting = service.new_visit(args.employee, today)
            print(f"Assistant: {greeting}")
        print(f"Conversation ID: {conversation_id}")
        print(f"Run log: {logger.path}")
        while True:
            try:
                message = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if message.lower() in {"/quit", "/exit"}:
                break
            if message:
                turn = handle_turn(service, args.employee, conversation_id, message, today)
                print(f"Assistant: {turn.reply}")
    finally:
        service.close()


if __name__ == "__main__":
    main()
