"""Запись токена FinamPy в отдельном процессе."""

import sys

from FinamPy import FinamPy


def main() -> int:
    secret = sys.stdin.read().strip()
    if not secret:
        return 1
    FinamPy.logger.disabled = True
    client = FinamPy(access_token=secret)
    client.close_channel()
    return int(client.get_long_token_from_keyring("FinamPy", "access_token") != secret)


if __name__ == "__main__":
    raise SystemExit(main())
