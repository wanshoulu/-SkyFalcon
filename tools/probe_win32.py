"""Probe last win32/win_amd64 wheels for compiled deps on py3.10 32-bit."""
import re
import urllib.request

M = "https://mirrors.aliyun.com/pypi/simple/"

for pkg in ["scipy", "matplotlib", "rtree", "numpy"]:
    idx = urllib.request.urlopen(M + pkg + "/", timeout=15).read().decode()
    whls = re.findall(r'href="([^"]+\.whl[^"]*)"', idx)
    win32 = [w for w in whls if "win32" in w]
    amd64 = [w for w in whls if "win_amd64" in w]
    print(pkg, "total:", len(whls), "| win32:", len(win32), "| amd64:", len(amd64))
    for w in win32[-4:]:
        print("  win32:", w.split("#")[0].split("/")[-1])
