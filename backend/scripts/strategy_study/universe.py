"""跨板块压力测试。仅去掉主板限制，沿用原规则、持有期、成本、排序及各项通过标准。"""

from __future__ import annotations

import argparse
import json

from portfolio import run as simulate
from prepare import ROOT
from rules import as_dsl
from scan import run as scan

WIDE = ROOT / "wide"


def expand():
    WIDE.mkdir(exist_ok=True)
    chosen = {}
    for study in (ROOT, ROOT / "defensive", ROOT / "trend"):
        items = json.loads((study / "shortlist.json").read_text(encoding="utf8"))
        for key, item in items.items():
            if key in chosen:
                raise ValueError(f"策略编号冲突 {key}")
            rules = [r for r in item["rules"] if r[0] != "is_main_board"]
            if len(rules) != len(item["rules"]) - 1:
                raise ValueError(f"缺少主板限制 {key}")
            regime = item["regime"]
            chosen[key] = dict(
                item, rules=rules, dsl=as_dsl(rules, None if regime == 9 else regime)
            )
    path = WIDE / "shortlist.json"
    data = json.dumps(chosen, ensure_ascii=False, indent=1)
    if path.exists() and path.read_text(encoding="utf8") != data:
        raise ValueError("跨市场压力检验清单已冻结")
    path.write_text(data, encoding="utf8")
    print(len(chosen), "frozen", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["review", "early"])
    args = parser.parse_args()
    expand()
    batches = {
        "review": [
            ("pit", "train"),
            ("pit", "validation"),
            ("pit", "holdout"),
            ("ths", "holdout"),
            ("ths", "recent"),
        ],
        "early": [("early", "early")],
    }
    for src, split in batches[args.job]:
        scan(src, split, study_dir=WIDE, frozen_only=True)
        simulate(src, split, study_dir=WIDE)
