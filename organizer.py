"""Your solution goes here. Feel free to restructure/rename as you see fit."""

import argparse

from streamer import Streamer


class Organizer:
    def add_event(self, event):
        """Called once per event, in arrival order."""
        raise NotImplementedError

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
