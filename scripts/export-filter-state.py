#!/usr/bin/env python3
from __future__ import annotations

import sys

from filtering_lib import CURRENT, filter_state_bytes


if __name__ == "__main__":
    for block in filter_state_bytes(CURRENT):
        sys.stdout.buffer.write(block)
