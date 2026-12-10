#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从任意工作目录启动 SSGW-GB 命令行（会把仓库根目录加入 sys.path）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ssgw.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
