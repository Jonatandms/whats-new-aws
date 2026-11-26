import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for path in (ROOT / "layers" / "common", ROOT / "lambdas" / "digest_daily"):
    sys.path.insert(0, str(path))
# Al final a propósito: solo para módulos propios como cost_report. Los tres
# handlers se llaman handler.py; `import handler` debe seguir resolviendo al
# de digest_daily (los otros dos se cargan por ruta en sus tests).
sys.path.append(str(ROOT / "lambdas" / "profile_weekly"))
