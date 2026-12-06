#!/usr/bin/env python3
import json
import re
import sys


def parse_seams(body):
    m = re.search(r"^#{2,3}\s*Test seams\s*$(.*?)(?=^#{2,3}\s|\Z)", body, re.S | re.M)
    if not m:
        return [], ["缺少「## Test seams」欄位"]
    out, errs = [], []
    for raw in re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S).splitlines():
        line = raw.strip().lstrip("-*").strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"[｜|]", line)]
        catches = next((p.split("：", 1)[1].strip() for p in parts if p.startswith("抓得到：")), "")
        misses = next((p.split("：", 1)[1].strip() for p in parts if p.startswith("抓不到：")), "")
        if not parts[0] or not catches:
            errs.append(f"seam 缺介面或「抓得到」：{line}")
        elif not misses:
            errs.append(f"seam 缺「抓不到」：{line}")
        else:
            out.append({"interface": parts[0], "catches": catches, "misses": misses})
    if errs:
        return [], errs
    if not out:
        return [], ["「## Test seams」內沒有任何 seam"]
    return out, []


def main():
    seams, errs = parse_seams(sys.stdin.read())
    for e in errs:
        print(e, file=sys.stderr)
    if errs:
        return 1
    print(json.dumps(seams, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
