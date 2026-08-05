"""Incrementally organize a stream of development activity events."""

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from math import isfinite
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
    if not isfinite(value):
        raise ValueError("ts must be finite")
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

    def __init__(self) -> None:
        self.prompts_by_id: Dict[str, Prompt] = {}
        self.subprompts_by_id: Dict[str, Subprompt] = {}
        self.subprompts_by_prompt_id: Dict[str, Set[str]] = defaultdict(set)
        self.children_by_parent_id: Dict[str, Set[str]] = defaultdict(set)
        self.roots_by_prompt_id: Dict[str, Set[str]] = defaultdict(set)
        self.waiting_for_prompt: Dict[str, Set[str]] = defaultdict(set)
        self.waiting_for_parent: Dict[str, Set[str]] = defaultdict(set)
        self.invalid_parent_by_child_id: Dict[str, Dict[str, str]] = {}
        self.goals_by_id: Dict[str, Goal] = {}
        self.goal_by_prompt_id: Dict[str, str] = {}

    def add_event(self, event: Mapping[str, Any]) -> bool:
        """Ingest one event atomically.

        Returns ``True`` when a new event is added and ``False`` for an exact
        duplicate. Invalid input and conflicting duplicate IDs raise
        ``ValueError`` before graph state is changed.
        """
        if not isinstance(event, Mapping):
            raise ValueError("event must be a mapping")
        event_type = event.get("type")
        if event_type == "prompt":
            prompt = Prompt.from_event(event)
            return self._add_prompt(prompt)
        if event_type == "subprompt":
            subprompt = Subprompt.from_event(event)
            return self._add_subprompt(subprompt)
        raise ValueError("unsupported event type: {!r}".format(event_type))

    def _add_prompt(self, prompt: Prompt) -> bool:
        current = self.prompts_by_id.get(prompt.id)
        if current is not None:
            if current == prompt:
                return False
            raise ValueError("conflicting prompt ID: {}".format(prompt.id))

        self.prompts_by_id[prompt.id] = prompt
        self.waiting_for_prompt.pop(prompt.id, None)
        self._infer_goals()
        return True

    def _add_subprompt(self, subprompt: Subprompt) -> bool:
        current = self.subprompts_by_id.get(subprompt.id)
        if current is not None:
            if current == subprompt:
                return False
            raise ValueError("conflicting subprompt ID: {}".format(subprompt.id))

        self.subprompts_by_id[subprompt.id] = subprompt
        self.subprompts_by_prompt_id[subprompt.prompt_id].add(subprompt.id)

        if subprompt.prompt_id not in self.prompts_by_id:
            self.waiting_for_prompt[subprompt.prompt_id].add(subprompt.id)

        if subprompt.parent_id is None:
            self.roots_by_prompt_id[subprompt.prompt_id].add(subprompt.id)
        else:
            self._resolve_parent(subprompt)

        waiting_children = self.waiting_for_parent.pop(subprompt.id, set())
        for child_id in waiting_children:
            self._attach_to_parent(self.subprompts_by_id[child_id], subprompt)
        return True

    def _resolve_parent(self, child: Subprompt) -> None:
        assert child.parent_id is not None
        parent = self.subprompts_by_id.get(child.parent_id)
        if parent is None:
            self.waiting_for_parent[child.parent_id].add(child.id)
            return
        self._attach_to_parent(child, parent)

    def _attach_to_parent(self, child: Subprompt, parent: Subprompt) -> None:
        if child.prompt_id != parent.prompt_id:
            self.invalid_parent_by_child_id[child.id] = {
                "subprompt_id": child.id,
                "parent_id": parent.id,
                "prompt_id": child.prompt_id,
                "parent_prompt_id": parent.prompt_id,
                "reason": "parent belongs to a different prompt",
            }
            return
        self.children_by_parent_id[parent.id].add(child.id)

    def _infer_goals(self) -> None:
        prompts_by_session: Dict[str, List[Prompt]] = defaultdict(list)
        for prompt in self.prompts_by_id.values():
            prompts_by_session[prompt.session].append(prompt)

        goals: Dict[str, Goal] = {}
        membership: Dict[str, str] = {}
        for session in sorted(prompts_by_session):
            ordered = sorted(
                prompts_by_session[session], key=lambda item: (item.ts, item.id)
            )
            segment: List[Prompt] = []
            for prompt in ordered:
                if segment and prompt.ts - segment[-1].ts > GOAL_GAP:
                    self._record_goal(segment, goals, membership)
                    segment = []
                segment.append(prompt)
            if segment:
                self._record_goal(segment, goals, membership)

        self.goals_by_id = goals
        self.goal_by_prompt_id = membership

    @staticmethod
    def _record_goal(
        prompts: List[Prompt],
        goals: Dict[str, Goal],
        membership: Dict[str, str],
    ) -> None:
        first = prompts[0]
        goal_id = "goal:{}:{}".format(first.session, first.id)
        name = " ".join(first.text.split())
        if len(name) > GOAL_NAME_LIMIT:
            name = name[: GOAL_NAME_LIMIT - 3].rstrip() + "..."
        prompt_ids = tuple(prompt.id for prompt in prompts)
        goals[goal_id] = Goal(goal_id, first.session, name, prompt_ids)
        for prompt_id in prompt_ids:
            membership[prompt_id] = goal_id

    def snapshot(self) -> Dict[str, Any]:
        """Return a fresh, JSON-serializable view of current graph state."""
        prompt_order = sorted(
            self.prompts_by_id.values(), key=lambda item: (item.ts, item.id)
        )
        subprompt_order = sorted(
            self.subprompts_by_id.values(), key=lambda item: (item.ts, item.id)
        )
        goal_order = sorted(
            self.goals_by_id.values(),
            key=lambda goal: self._prompt_sort_key(goal.prompt_ids[0]),
        )

        prompts: Dict[str, Dict[str, Any]] = {}
        for prompt in prompt_order:
            item = asdict(prompt)
            item["goal_id"] = self.goal_by_prompt_id[prompt.id]
            item["subprompt_ids"] = self._sorted_subprompt_ids(
                self.subprompts_by_prompt_id.get(prompt.id, set())
            )
            prompts[prompt.id] = item

        subprompts: Dict[str, Dict[str, Any]] = {}
        for subprompt in subprompt_order:
            item = asdict(subprompt)
            item["files"] = list(subprompt.files)
            item["children_ids"] = self._sorted_subprompt_ids(
                self.children_by_parent_id.get(subprompt.id, set())
            )
            subprompts[subprompt.id] = item

        unresolved: List[Dict[str, Any]] = []
        promptless: List[str] = []
        parentless: List[str] = []
        for subprompt in subprompt_order:
            waiting_for = []
            if subprompt.prompt_id not in self.prompts_by_id:
                promptless.append(subprompt.id)
                waiting_for.append({"type": "prompt", "id": subprompt.prompt_id})
            if (
                subprompt.parent_id is not None
                and subprompt.parent_id not in self.subprompts_by_id
            ):
                parentless.append(subprompt.id)
                waiting_for.append({"type": "parent", "id": subprompt.parent_id})
            if waiting_for:
                unresolved.append(
                    {"subprompt_id": subprompt.id, "waiting_for": waiting_for}
                )

        roots = {
            prompt_id: self._sorted_subprompt_ids(ids)
            for prompt_id, ids in sorted(self.roots_by_prompt_id.items())
            if ids
        }
        children = {
            parent_id: self._sorted_subprompt_ids(ids)
            for parent_id, ids in sorted(self.children_by_parent_id.items())
            if ids
        }
        goals = []
        for goal in goal_order:
            item = asdict(goal)
            item["prompt_ids"] = list(goal.prompt_ids)
            goals.append(item)

        return {
            "counts": {
                "events": len(prompts) + len(subprompts),
                "goals": len(goals),
                "prompts": len(prompts),
                "subprompts": len(subprompts),
                "unresolved_subprompts": len(unresolved),
                "invalid_relationships": len(self.invalid_parent_by_child_id),
            },
            "goals": goals,
            "prompts": prompts,
            "subprompts": subprompts,
            "roots_by_prompt": roots,
            "children_by_parent": children,
            "promptless_subprompt_ids": promptless,
            "parentless_subprompt_ids": parentless,
            "unresolved": unresolved,
            "invalid_relationships": [
                dict(self.invalid_parent_by_child_id[child_id])
                for child_id in self._sorted_subprompt_ids(
                    set(self.invalid_parent_by_child_id)
                )
            ],
        }

    def render(self, full: bool = False) -> str:
        """Render the current state as a deterministic human-readable view."""
        snapshot = self.snapshot()
        if full:
            lines = self._render_full(snapshot)
        else:
            lines = self._render_summary(snapshot)
        self._render_issues(snapshot, lines)
        return "\n".join(lines)

    def _render_summary(self, snapshot: Dict[str, Any]) -> List[str]:
        counts = snapshot["counts"]
        lines = [
            "Development graph summary (summarized; use --full for all subprompts)",
            "{} goals, {} prompts, {} subprompts, {} events".format(
                counts["goals"],
                counts["prompts"],
                counts["subprompts"],
                counts["events"],
            ),
        ]
        for goal in snapshot["goals"]:
            prompt_ids = goal["prompt_ids"]
            subprompt_count = sum(
                len(snapshot["prompts"][prompt_id]["subprompt_ids"])
                for prompt_id in prompt_ids
            )
            lines.append("")
            lines.append(
                "Goal: {} ({} prompts, {} subprompts)".format(
                    goal["name"], len(prompt_ids), subprompt_count
                )
            )
            for prompt_id in prompt_ids:
                prompt = snapshot["prompts"][prompt_id]
                lines.append(
                    "  Prompt {}: {} ({} subprompts)".format(
                        prompt_id, prompt["text"], len(prompt["subprompt_ids"])
                    )
                )
        return lines

    def _render_full(self, snapshot: Dict[str, Any]) -> List[str]:
        counts = snapshot["counts"]
        lines = [
            "Development graph (complete)",
            "{} goals, {} prompts, {} subprompts, {} events".format(
                counts["goals"],
                counts["prompts"],
                counts["subprompts"],
                counts["events"],
            ),
        ]
        rendered: Set[str] = set()

        for goal in snapshot["goals"]:
            lines.append("")
            lines.append(
                "Goal: {} ({} prompts)".format(
                    goal["name"], len(goal["prompt_ids"])
                )
            )
            for prompt_id in goal["prompt_ids"]:
                prompt = snapshot["prompts"][prompt_id]
                lines.append("  Prompt {}: {}".format(prompt_id, prompt["text"]))
                roots = snapshot["roots_by_prompt"].get(prompt_id, [])
                if not prompt["subprompt_ids"]:
                    lines.append("    (no subprompts)")
                elif not roots:
                    lines.append("    (no resolved roots; see detached section)")
                for root_id in roots:
                    self._render_subprompt(
                        root_id, snapshot, lines, 2, set(), rendered
                    )

        detached = [
            subprompt_id
            for subprompt_id in snapshot["subprompts"]
            if subprompt_id not in rendered
        ]
        if detached:
            lines.append("")
            lines.append("Detached or cyclic subprompts:")
            for subprompt_id in detached:
                if subprompt_id not in rendered:
                    self._render_subprompt(
                        subprompt_id, snapshot, lines, 1, set(), rendered
                    )
        return lines

    def _render_subprompt(
        self,
        subprompt_id: str,
        snapshot: Dict[str, Any],
        lines: List[str],
        depth: int,
        active: Set[str],
        rendered: Set[str],
    ) -> None:
        indent = "  " * depth
        if subprompt_id in active:
            lines.append("{}[cycle to {}]".format(indent, subprompt_id))
            return
        if subprompt_id in rendered:
            lines.append("{}[already shown {}]".format(indent, subprompt_id))
            return

        subprompt = snapshot["subprompts"][subprompt_id]
        lines.append(
            "{}{}: {}".format(indent, subprompt_id, subprompt["headline"])
        )
        rendered.add(subprompt_id)
        next_active = set(active)
        next_active.add(subprompt_id)
        for child_id in snapshot["children_by_parent"].get(subprompt_id, []):
            self._render_subprompt(
                child_id, snapshot, lines, depth + 1, next_active, rendered
            )

    @staticmethod
    def _render_issues(snapshot: Dict[str, Any], lines: List[str]) -> None:
        lines.append("")
        unresolved = snapshot["unresolved"]
        if unresolved:
            lines.append("Unresolved references:")
            for item in unresolved:
                waits = ", ".join(
                    "{} {}".format(reference["type"], reference["id"])
                    for reference in item["waiting_for"]
                )
                lines.append(
                    "  {} waiting for {}".format(item["subprompt_id"], waits)
                )
        else:
            lines.append("Unresolved references: none")

        invalid = snapshot["invalid_relationships"]
        if invalid:
            lines.append("Invalid relationships:")
            for item in invalid:
                lines.append(
                    "  {} -> {}: parent prompt {} does not match {}".format(
                        item["subprompt_id"],
                        item["parent_id"],
                        item["parent_prompt_id"],
                        item["prompt_id"],
                    )
                )
        else:
            lines.append("Invalid relationships: none")

    def _prompt_sort_key(self, prompt_id: str) -> Tuple[float, str]:
        prompt = self.prompts_by_id[prompt_id]
        return prompt.ts, prompt.id

    def _subprompt_sort_key(self, subprompt_id: str) -> Tuple[float, str]:
        subprompt = self.subprompts_by_id[subprompt_id]
        return subprompt.ts, subprompt.id

    def _sorted_subprompt_ids(self, ids: Set[str]) -> List[str]:
        return sorted(ids, key=self._subprompt_sort_key)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Organize a stream of development activity events."
    )
    parser.add_argument(
        "--path", default=str(Path(__file__).with_name("events.json"))
    )
    parser.add_argument("--interval", type=float, default=0.1)
    parser.add_argument(
        "--full", action="store_true", help="print every prompt and subprompt"
    )
    args = parser.parse_args()

    organizer = Organizer()
    for event in Streamer(args.path, args.interval).events():
        organizer.add_event(event)
    print(organizer.render(full=args.full))


if __name__ == "__main__":
    main()
