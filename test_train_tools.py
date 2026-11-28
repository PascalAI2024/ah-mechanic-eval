"""train.py carries its own copy of the tool schema; it must equal run_eval.TOOLS or training and eval prompts differ."""
import ast, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_eval as R  # noqa: E402
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "train.py"), encoding="utf-8").read()
node = next(n for n in ast.parse(src).body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "TOOLS")
assert ast.literal_eval(node.value) == R.TOOLS, "train.py TOOLS drifted from run_eval.TOOLS"
print("tools schema equal: ok")
