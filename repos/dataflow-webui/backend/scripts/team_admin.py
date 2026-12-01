"""Host-only initialization; never exposed as an HTTP route."""
import argparse
import getpass
import os
from pathlib import Path
from app.services.data_library import LibraryError
from app.services.team_store import TeamStore


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--name', default='admin')
    parser.add_argument('--state', type=Path, default=Path(os.environ.get('DATAFLOW_TEAM_DIR', 'data/collaboration')))
    parser.add_argument('--legacy-root', type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    store = TeamStore(args.state)
    if store.is_initialized():
        raise SystemExit('管理员已初始化，请使用原账号登录。')
    first = getpass.getpass('管理员密码（至少 12 字符）: ')
    if first != getpass.getpass('再次输入: '):
        raise SystemExit('密码不一致')
    try:
        store.initialize(args.name, first, args.legacy_root)
    except LibraryError as exc:
        raise SystemExit(str(exc)) from exc
    print('管理员与默认项目初始化完成。请在浏览器登录。')


if __name__ == '__main__':
    main()
