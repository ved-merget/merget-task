"""Event streamer — provided code, DO NOT MODIFY.

Simulates a live feed of development-activity events. Events arrive one at a
time on a fixed interval, in *arrival order* (which is NOT guaranteed to match
their timestamps — the network is unkind).
"""

import argparse
import json
import time


class Streamer:
    def __init__(self, path="events.json", interval=0.1):
        with open(path) as f:
            self._events = json.load(f)
        self.interval = interval

    def events(self):
        """Yield one event dict at a time, pausing `interval` seconds between
        each. The stream ends when the underlying feed is exhausted."""
        for event in self._events:
            time.sleep(self.interval)
            yield event


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print the raw event stream.")
    parser.add_argument("--path", default="events.json")
    parser.add_argument("--interval", type=float, default=0.1)
    args = parser.parse_args()

    for event in Streamer(args.path, args.interval).events():
        print(json.dumps(event))
