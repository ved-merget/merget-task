"""Incrementally organize a stream of development activity events."""

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from streamer import Streamer


GOAL_GAP = 1_800
GOAL_NAME_LIMIT = 64


def _required(event: Mapping[str, Any], fields: Tuple[str, ...]) -> None:
    missing = [field for field in fields if field not in event]
    if missing:
        raise ValueError("missing required field(s): {}".format(", ".join(missing)))


def _nonempty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("{} must be a non-empty string".format(field))
    return value


def _timestamp(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("ts must be a number")
    return value


@dataclass(frozen=True)
class Prompt:
    id: str
    session: str
    ts: float
    text: str

    @classmethod
    def from_event(cls, event: Mapping[str, Any]) -> "Prompt":
        _required(event, ("id", "session", "ts", "text"))
        return cls(
            id=_nonempty_string(event["id"], "id"),
            session=_nonempty_string(event["session"], "session"),
            ts=_timestamp(event["ts"]),
            text=_nonempty_string(event["text"], "text"),
        )


@dataclass(frozen=True)
class Subprompt:
    id: str
    prompt_id: str
    parent_id: Optional[str]
    ts: float
    headline: str
    files: Tuple[str, ...]

    @classmethod
    def from_event(cls, event: Mapping[str, Any]) -> "Subprompt":
        _required(
            event,
            ("id", "prompt_id", "parent_id", "ts", "headline", "files"),
        )
        parent_id = event["parent_id"]
        if parent_id is not None:
            parent_id = _nonempty_string(parent_id, "parent_id")
        files = event["files"]
        if not isinstance(files, (list, tuple)) or any(
            not isinstance(path, str) or not path for path in files
        ):
            raise ValueError("files must be a list of non-empty strings")
        return cls(
            id=_nonempty_string(event["id"], "id"),
            prompt_id=_nonempty_string(event["prompt_id"], "prompt_id"),
            parent_id=parent_id,
            ts=_timestamp(event["ts"]),
            headline=_nonempty_string(event["headline"], "headline"),
            files=tuple(files),
        )


@dataclass(frozen=True)
class Goal:
    id: str
    session: str
    name: str
    prompt_ids: Tuple[str, ...]


class Organizer:
    """Maintain an inspectable development graph as events arrive."""

    def snapshot(self):
        """Return or print the current state of the DAG, callable at any
        point mid-stream. Include orphaned events still awaiting parents."""
        raise NotImplementedError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--path", default="events.json")
    parser.add_argument("--interval", type=float, default=0.1)
    args = parser.parse_args()

    organizer = Organizer()
    for event in Streamer(args.path, args.interval).events():
        organizer.add_event(event)
    organizer.snapshot()


if __name__ == "__main__":
    main()
