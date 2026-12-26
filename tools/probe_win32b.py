"""Probe scipy cp310-win32 wheels and rtree pure-python wheels."""
import re
import urllib.request

M = "https://mirrors.aliyun.com/pypi/simple/"

idx = urllib.request.urlopen(M + "scipy/", timeout=15).read().decode()
whls = re.findall(r'href="([^"]+\.whl[^"]*)"', idx)
cp310_win32 = [w for w in whls if "cp310" in w and "win32" in w]
print("scipy cp310 win32:", len(cp310_win32))
for w in cp310_win32[-5:]:
    print(" ", w.split("#")[0].split("/")[-1])

idx2 = urllib.request.urlopen(M + "rtree/", timeout=15).read().decode()
whls2 = re.findall(r'href="([^"]+\.whl[^"]*)"', idx2)
py3 = [w for w in whls2 if "py3-none-any" in w]
print("rtree py3-none-any:", len(py3))
for w in py3[-3:]:
    print(" ", w.split("#")[0].split("/")[-1])
