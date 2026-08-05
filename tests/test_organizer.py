import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from organizer import Organizer


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def prompt(event_id="p1", session="s1", ts=0, text="Build authentication"):
    return {
        "type": "prompt",
        "id": event_id,
        "session": session,
        "ts": ts,
        "text": text,
    }


def subprompt(
    event_id="sp1",
    prompt_id="p1",
    parent_id=None,
    ts=1,
    headline=None,
    files=None,
):
    return {
        "type": "subprompt",
        "id": event_id,
        "prompt_id": prompt_id,
        "parent_id": parent_id,
        "ts": ts,
        "headline": headline or "Work on {}".format(event_id),
        "files": files or [],
    }


class IncrementalGraphTests(unittest.TestCase):
    def test_prompt_arrives_before_subprompts(self):
        organizer = Organizer()
        organizer.add_event(prompt())
        organizer.add_event(subprompt())

        state = organizer.snapshot()
        self.assertEqual(state["roots_by_prompt"]["p1"], ["sp1"])
        self.assertEqual(state["prompts"]["p1"]["subprompt_ids"], ["sp1"])
        self.assertEqual(state["unresolved"], [])

    def test_subprompt_arrives_before_prompt_and_resolves(self):
        organizer = Organizer()
        organizer.add_event(subprompt())

        state = organizer.snapshot()
        self.assertEqual(state["promptless_subprompt_ids"], ["sp1"])
        self.assertEqual(
            state["unresolved"],
            [
                {
                    "subprompt_id": "sp1",
                    "waiting_for": [{"type": "prompt", "id": "p1"}],
                }
            ],
        )

        organizer.add_event(prompt())
        self.assertEqual(organizer.snapshot()["unresolved"], [])

    def test_child_and_grandchild_arrive_before_parent(self):
        organizer = Organizer()
        organizer.add_event(prompt())
        organizer.add_event(subprompt("sp3", parent_id="sp2", ts=3))
        organizer.add_event(subprompt("sp2", parent_id="sp1", ts=2))

        before_parent = organizer.snapshot()
        self.assertEqual(before_parent["parentless_subprompt_ids"], ["sp2"])
        self.assertEqual(before_parent["children_by_parent"]["sp2"], ["sp3"])

        organizer.add_event(subprompt("sp1", ts=1))
        state = organizer.snapshot()
        self.assertEqual(state["unresolved"], [])
        self.assertEqual(state["roots_by_prompt"]["p1"], ["sp1"])
        self.assertEqual(state["children_by_parent"]["sp1"], ["sp2"])
        self.assertEqual(state["children_by_parent"]["sp2"], ["sp3"])

    def test_branches_and_multiple_roots_are_preserved(self):
        organizer = Organizer()
        for event in (
            prompt(),
            subprompt("root-2", ts=2),
            subprompt("child-2", parent_id="root-1", ts=4),
            subprompt("root-1", ts=1),
            subprompt("child-1", parent_id="root-1", ts=3),
        ):
            organizer.add_event(event)

        state = organizer.snapshot()
        self.assertEqual(state["roots_by_prompt"]["p1"], ["root-1", "root-2"])
        self.assertEqual(
            state["children_by_parent"]["root-1"], ["child-1", "child-2"]
        )

    def test_out_of_order_graph_with_tied_timestamps_is_deterministic(self):
        events = [
            prompt("p1", ts=0),
            subprompt("z-root", ts=10),
            subprompt("a-child", parent_id="root", ts=5),
            subprompt("z-child", parent_id="root", ts=5),
            subprompt("root", ts=2),
            subprompt("grandchild", parent_id="a-child", ts=5),
        ]
        forward = Organizer()
        reverse = Organizer()
        for event in events:
            forward.add_event(event)
        for event in reversed(events):
            reverse.add_event(event)

        # Replaying an already-seen event must not disturb ordering or graph
        # state, even after all of its descendants have been attached.
        before_replay = forward.snapshot()
        self.assertFalse(forward.add_event(dict(events[2])))
        self.assertEqual(forward.snapshot(), before_replay)

        expected = {
            "roots_by_prompt": {"p1": ["root", "z-root"]},
            "children_by_parent": {
                "a-child": ["grandchild"],
                "root": ["a-child", "z-child"],
            },
            "unresolved": [],
        }
        for state in (forward.snapshot(), reverse.snapshot()):
            self.assertEqual(state["roots_by_prompt"], expected["roots_by_prompt"])
            self.assertEqual(
                state["children_by_parent"], expected["children_by_parent"]
            )
            self.assertEqual(state["unresolved"], expected["unresolved"])
        self.assertEqual(forward.snapshot(), reverse.snapshot())

    def test_subprompt_can_wait_for_prompt_and_parent(self):
        organizer = Organizer()
        organizer.add_event(subprompt("child", parent_id="parent"))

        state = organizer.snapshot()
        self.assertEqual(state["promptless_subprompt_ids"], ["child"])
        self.assertEqual(state["parentless_subprompt_ids"], ["child"])
        self.assertEqual(
            state["unresolved"][0]["waiting_for"],
            [
                {"type": "prompt", "id": "p1"},
                {"type": "parent", "id": "parent"},
            ],
        )

        organizer.add_event(prompt())
        organizer.add_event(subprompt("parent", ts=0))
        state = organizer.snapshot()
        self.assertEqual(state["unresolved"], [])
        self.assertEqual(state["children_by_parent"]["parent"], ["child"])

    def test_duplicates_are_idempotent_and_conflicts_are_atomic(self):
        organizer = Organizer()
        event = subprompt(files=["app.py"])
        self.assertTrue(organizer.add_event(event))
        self.assertFalse(organizer.add_event(dict(event)))
        before_conflict = organizer.snapshot()

        conflicting = dict(event, headline="Different work")
        with self.assertRaisesRegex(ValueError, "conflicting subprompt ID"):
            organizer.add_event(conflicting)
        self.assertEqual(organizer.snapshot(), before_conflict)

    def test_malformed_event_does_not_partially_mutate_state(self):
        organizer = Organizer()
        before = organizer.snapshot()
        with self.assertRaisesRegex(ValueError, "missing required field"):
            organizer.add_event({"type": "prompt", "id": "p1"})
        self.assertEqual(organizer.snapshot(), before)

    def test_non_finite_timestamp_is_rejected_without_mutation(self):
        organizer = Organizer()
        before = organizer.snapshot()
        with self.assertRaisesRegex(ValueError, "ts must be finite"):
            organizer.add_event(prompt(ts=math.nan))
        self.assertEqual(organizer.snapshot(), before)

    def test_cross_prompt_parent_is_invalid_not_attached(self):
        organizer = Organizer()
        organizer.add_event(prompt("p1"))
        organizer.add_event(prompt("p2", ts=1))
        organizer.add_event(subprompt("parent", prompt_id="p1"))
        organizer.add_event(
            subprompt("child", prompt_id="p2", parent_id="parent", ts=2)
        )

        state = organizer.snapshot()
        self.assertNotIn("parent", state["children_by_parent"])
        self.assertEqual(state["unresolved"], [])
        self.assertEqual(
            state["invalid_relationships"][0]["reason"],
            "parent belongs to a different prompt",
        )


class GoalInferenceTests(unittest.TestCase):
    def test_grouping_is_deterministic_across_arrival_orders(self):
        events = [
            prompt("p1", "s1", 0, "First goal"),
            prompt("p2", "s1", 1_800, "Related follow-up"),
            prompt("p3", "s1", 3_601, "Later goal"),
            prompt("p4", "s2", 10, "Other session"),
        ]
        forward = Organizer()
        reverse = Organizer()
        for event in events:
            forward.add_event(event)
        for event in reversed(events):
            reverse.add_event(event)

        self.assertEqual(forward.snapshot()["goals"], reverse.snapshot()["goals"])
        self.assertEqual(
            [goal["prompt_ids"] for goal in forward.snapshot()["goals"]],
            [["p1", "p2"], ["p4"], ["p3"]],
        )

    def test_late_prompt_can_bridge_and_reassign_goals(self):
        organizer = Organizer()
        organizer.add_event(prompt("p1", ts=0, text="Initial objective"))
        organizer.add_event(prompt("p3", ts=3_000, text="Continuation"))
        self.assertEqual(len(organizer.snapshot()["goals"]), 2)

        organizer.add_event(prompt("p2", ts=1_500, text="Connecting work"))
        goals = organizer.snapshot()["goals"]
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["id"], "goal:s1:p1")
        self.assertEqual(goals[0]["name"], "Initial objective")
        self.assertEqual(goals[0]["prompt_ids"], ["p1", "p2", "p3"])


class SnapshotAndRenderingTests(unittest.TestCase):
    def test_snapshot_is_json_serializable_and_isolated(self):
        organizer = Organizer()
        organizer.add_event(prompt())
        organizer.add_event(subprompt(files=["app.py"]))
        state = organizer.snapshot()
        json.dumps(state)

        state["prompts"]["p1"]["text"] = "mutated"
        state["subprompts"]["sp1"]["files"].append("changed.py")
        fresh = organizer.snapshot()
        self.assertEqual(fresh["prompts"]["p1"]["text"], "Build authentication")
        self.assertEqual(fresh["subprompts"]["sp1"]["files"], ["app.py"])

    def test_full_rendering_is_branch_aware_and_cycle_safe(self):
        organizer = Organizer()
        organizer.add_event(prompt())
        organizer.add_event(subprompt("a", parent_id="b", ts=1))
        organizer.add_event(subprompt("b", parent_id="a", ts=2))

        rendered = organizer.render(full=True)
        self.assertIn("Detached or cyclic subprompts:", rendered)
        self.assertIn("[cycle to a]", rendered)
        self.assertIn("Unresolved references: none", rendered)

    def test_summary_always_explains_unresolved_references(self):
        organizer = Organizer()
        organizer.add_event(subprompt("child", parent_id="missing"))

        rendered = organizer.render()
        self.assertIn("summarized", rendered)
        self.assertIn("child waiting for prompt p1, parent missing", rendered)


class CommandLineTests(unittest.TestCase):
    def run_cli(self, events, *arguments):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.json"
            path.write_text(json.dumps(events), encoding="utf-8")
            return subprocess.run(
                [
                    sys.executable,
                    str(PROJECT_ROOT / "organizer.py"),
                    "--path",
                    str(path),
                    *arguments,
                ],
                cwd=str(PROJECT_ROOT),
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )

    def test_default_cli_prints_summary(self):
        result = self.run_cli([prompt()])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Development graph summary", result.stdout)
        self.assertIn("1 goals, 1 prompts", result.stdout)

    def test_interval_zero_and_full_output(self):
        result = self.run_cli(
            [prompt(), subprompt(headline="Create login form")],
            "--interval",
            "0",
            "--full",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Development graph (complete)", result.stdout)
        self.assertIn("sp1: Create login form", result.stdout)


if __name__ == "__main__":
    unittest.main()
