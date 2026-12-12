"""Rebuild the Enhance target from before/after (pre-master, Mixea) pairs."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from mastering_lab.enhance import learn_target  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--pair', nargs=2, action='append', required=True, metavar=('BEFORE', 'AFTER'))
    ap.add_argument('--out', default=str(ROOT / 'settings' / 'enhance_target.json'))
    args = ap.parse_args(argv)
    target = learn_target([(Path(b), Path(a)) for b, a in args.pair])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(target, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('mid_db:', ' '.join('n/a' if v is None else f'{v:.1f}' for v in target['mid_db']))
    print('side_vs_mid_db:', ' '.join('n/a' if v is None else f'{v:.1f}' for v in target['side_vs_mid_db']))
    print(f"glue_spread_db: {target['glue_spread_db']:.2f}")
    print('wrote', out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
