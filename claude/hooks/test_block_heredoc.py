import json, subprocess, sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import agent_paths as AP

WS = AP.WORKSPACE
WSG = "/" + AP.WORKSPACE[0].lower() + AP.WORKSPACE[2:]
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "block_heredoc.py")
LT = chr(60) * 2
cases = [("heredoc", json.dumps({"tool_name": "Bash", "tool_input": {"command": "python3 - " + LT + "EOF\nprint(1)\nEOF"}}), 2),
         ("here-string", json.dumps({"tool_name": "Bash", "tool_input": {"command": "cat " + LT + "< hi"}}), 2),
         ("normal", json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls -la && python x.py > out.txt 2>&1"}}), 0),
         ("malformed", "garbage", 0)]
cmds = [("stdin-py 1103a", ("cd " + WS + "/my_agent/scratchpad/exp4 && python - 2>/dev/null; sed -i 'x' f"), 2),
        ("stdin-py 1103b", ("cd " + WSG + "/my_agent && python - </dev/null 2>/dev/null; ls"), 2),
        ("stdin-py exe", sys.executable.replace("\\", "/") + " - ", 2),
        ("stdin-py -u", "python -u -", 2), ("stdin-py launcher", "py -3 -", 2),
        ("py dash arg", "python tools/a.py --x - </dev/null", 0),
        ("py -B / -m", "python -B a.py && python -m pytest -q", 0)]
cases += [(n, json.dumps({"tool_name": "Bash", "tool_input": {"command": c}}), w) for n, c, w in cmds]
ok = True
for name, inp, want in cases:
    r = subprocess.run([sys.executable, H], input=inp, capture_output=True, text=True)
    print("%-12s exit %d (want %d) %s" % (name, r.returncode, want, "OK" if r.returncode == want else "FAIL"))
    ok &= r.returncode == want
print("HOOK SELFTEST", "PASS" if ok else "FAIL")
