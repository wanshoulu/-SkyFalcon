"""List scipy win32 wheels grouped by python tag."""
import re
import urllib.request

M = "https://mirrors.aliyun.com/pypi/simple/scipy/"
idx = urllib.request.urlopen(M, timeout=15).read().decode()
whls = re.findall(r'href="([^"]+\.whl[^"]*)"', idx)
for tag in ["py3-none", "cp310", "cp39", "cp38"]:
    sel = [w for w in whls if "win32" in w and tag in w]
    print(tag, "win32:", len(sel))
    for w in sel[-3:]:
        print(" ", w.split("#")[0].split("/")[-1])
