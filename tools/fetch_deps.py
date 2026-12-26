"""Bulk-download pure-python wheels for stonesoup deps, bypassing pip resolver."""
import pathlib
import re
import sys
import urllib.request

MIRROR = "https://mirrors.aliyun.com/pypi/simple/"
OUT = pathlib.Path(r"D:\model-builder\skyfalcon\.wheels")


def main(pkgs: list[str]) -> None:
    OUT.mkdir(exist_ok=True)
    for pkg in pkgs:
        idx = urllib.request.urlopen(MIRROR + pkg + "/", timeout=15).read().decode()
        whls = re.findall(r'href="([^"]+\.whl[^"]*)"', idx)
        py3 = [w for w in whls if "py3-none-any" in w]
        if not py3:
            print(pkg, "NO py3 wheel")
            continue
        # 阿里镜像 href 是相对路径（../../packages/...），基于 simple 页解析
        href = py3[-1].split("#")[0]
        if href.startswith("http"):
            url = href
        else:
            url = "https://mirrors.aliyun.com/pypi/" + href.replace("../../", "")
        fn = url.split("#")[0].split("/")[-1]
        urllib.request.urlretrieve(url, OUT / fn)  # noqa: S310 信任镜像源
        print(pkg, "->", fn)


if __name__ == "__main__":
    main(sys.argv[1:])
