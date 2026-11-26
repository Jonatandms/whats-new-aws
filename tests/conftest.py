import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT / "layers" / "common", ROOT / "lambdas" / "digest_daily"):
    sys.path.insert(0, str(path))
