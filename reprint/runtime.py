"""异地印台运行入口：独立数据库与端口，办理载单、第二版核交与执查询。

示例::

    python3 -B -m reprint.runtime --db press.sqlite3 init --policy post
    python3 -B -m reprint.runtime --db press.sqlite3 serve --port 8010 --policy post

``--policy pre`` 为印前核位印台，``post`` 为印后点收印台，``both`` 同时支持
两种依据（网页会说明本台规则）。服务只监听 127.0.0.1。
"""
import argparse
from contextlib import closing
from functools import partial
from pathlib import Path
import sqlite3
import sys

from desk.runtime import connect_database
from reprint.model import POLICY_BOTH, POLICY_POST, POLICY_PRE
from reprint.press import init_press_store, set_press_policy
from reprint.server import make_press_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='社区拓印工作坊异地印台')
    parser.add_argument('--db', required=True, type=Path, help='印台 SQLite 数据库路径')
    parser.add_argument('--policy', choices=(POLICY_PRE, POLICY_POST, POLICY_BOTH),
                        default=POLICY_POST, help='本台采用的核位规则（默认印后点收）')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init', help='初始化或重开印台库（夹具与复印表）')
    init.add_argument('--policy', choices=(POLICY_PRE, POLICY_POST, POLICY_BOTH),
                       default=argparse.SUPPRESS, help='本台采用的核位规则')
    serve = commands.add_parser('serve', help='打开印台网页')
    serve.add_argument('--port', type=int, default=8010)
    serve.add_argument('--policy', choices=(POLICY_PRE, POLICY_POST, POLICY_BOTH),
                       default=argparse.SUPPRESS, help='本台采用的核位规则')
    args = parser.parse_args(argv)
    policy = getattr(args, 'policy', POLICY_POST)
    if args.command == 'serve' and not 0 <= args.port <= 65535:
        parser.error('端口必须介于 0 和 65535 之间。')

    open_database = partial(connect_database, args.db)
    try:
        with closing(open_database()) as database:
            init_press_store(database, policy)
            set_press_policy(database, policy)
        if args.command == 'serve':
            with make_press_server(open_database, args.port, policy) as server:
                host, port = server.server_address
                print(f'异地印台 http://{host}:{port}/reprint （核位规则：{policy}）',
                      flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except (LookupError, ValueError, OSError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
