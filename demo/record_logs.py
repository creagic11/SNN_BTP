"""Record the four test-suite runs shown by the demo page when no local server is running.

    python demo/record_logs.py      # writes demo/data/logs.js
"""

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from serve import JOBS, ROOT, job as getjob  # noqa: E402

logs = {}
for job in JOBS:
    cmd, cwd = getjob(job)
    print("running", job, flush=True)
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    where = "." if cwd == ROOT else "formal/ (temporary copy)"
    out = r.stdout + r.stderr
    out = out.replace(str(ROOT), "<repository>")
    logs[job] = f"$ {' '.join(Path(c).name if i == 0 else c for i, c in enumerate(cmd))}   (in {where})\n{out}\n[exit code {r.returncode}]"
stamp = datetime.date.today().isoformat()
(HERE / "data" / "logs.js").write_text(f"// recorded {stamp}\nwindow.HUSH_LOGS = " + json.dumps(logs) + ";\n")
print("wrote demo/data/logs.js")
