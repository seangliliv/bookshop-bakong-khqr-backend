"""Idle worker. Phase 0 stays up and does not call Bakong."""

import signal
import time


def main() -> None:
    stop = False

    def handle(_signum, _frame) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    print("worker up; no bakong calls", flush=True)
    while not stop:
        time.sleep(1)


if __name__ == "__main__":
    main()
