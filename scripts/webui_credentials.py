"""Read credentials for host-side scripts using the local WebUI gateway."""
from getpass import getpass
import os
import sys
from urllib.parse import urlsplit


def local_login_payload(base):
    url = urlsplit(base)
    if (url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost', '::1'}
        or url.username or url.password or url.path not in {'', '/'} or url.query or url.fragment):
        raise ValueError('Use the loopback WebUI gateway for this script.')
    password = os.environ.get('DATAFLOW_WEBUI_PASSWORD')
    if not password:
        if not sys.stdin.isatty():
            raise RuntimeError('Set DATAFLOW_WEBUI_PASSWORD to run without a terminal.')
        password = getpass('WebUI password: ')
    return {'name': os.environ.get('DATAFLOW_WEBUI_USERNAME', 'admin'), 'password': password}
