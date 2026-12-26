"""Fetch PyPI simple index wheel URLs for pure-python deps (bypass pip resolver)."""
import re
import sys
import urllib.request

MIRROR = "https://mirrors.aliyun.com/pypi/simple/"


def wheels(pkg: str) -> list[str]:
    idx = urllib.request.urlopen(MIRROR + pkg + "/", timeout=15).read().decode()
    return re.findall(r'href="([^"]+\.whl[^"]*)"', idx)


if __name__ == "__main__":
    pkg = sys.argv[1]
    for u in wheels(pkg)[-8:]:
        print(u)
