"""``python -m areamarker`` の入り口。

スタートアップからは作業ディレクトリに頼らず、このファイルのパスを
直接指定して起動される（autostart.startup_command を参照）。
"""

import sys
from pathlib import Path

if not __package__:
    # 直接の起動では、先頭がこのパッケージの中になっている。親に替えて、
    # areamarker を読み込めるようにする。
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

from areamarker.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
