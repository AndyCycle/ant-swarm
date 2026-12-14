"""Fixed, private-reference CSV-analysis and BigCodeBench Hard fixtures.

Preparation is deterministic and does not call a model. Run every oracle before
starting candidates. The caller owns container creation, /app population and removal.
"""

import ast
import csv
import importlib.util
import json
import shutil
import sys
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

from .usable_agents import ROOT, docker, execute, write_json

DA_REV = "3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c"
DA_IDS = (70, 77, 109, 118, 142, 177)
BC_ANCHORS = (12, 36, 60, 84, 108, 132)
BC_INDICES = (13, 36, 60, 84, 108, 133)
DA_BASE = f"https://raw.githubusercontent.com/InfiAgent/InfiAgent/{DA_REV}/examples/DA-Agent/"
BC_BASE = "https://datasets-server.huggingface.co/rows?dataset=bigcode%2Fbigcodebench-hard&config=default&split=v0.1.4"
SYSTEM = ("Complete the user's task using the Linux terminal. Inspect available inputs, "
          "write and verify solution.py in /app, and preserve supplied data. "
          "Keep temporary checks in /tmp. Finish when the solution is ready.")

# Written independently from each public question; never copied from labels.
DA_REFERENCES = {
    23: """import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error
d = pd.read_csv('unemployement_industry.csv')
xtrain, xtest, ytrain, ytest = train_test_split(d[['Mar.2019']], d['Mar.2020'], test_size=0.3, random_state=42)
model = LinearRegression().fit(xtrain, ytrain)
print(f'@Mean_Squared_Error[{mean_squared_error(ytest, model.predict(xtest)):.2f}]')
""",
    70: """import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error
d = pd.read_csv('beauty and the labor market.csv')
features = ['exper', 'looks', 'union', 'goodhlth', 'black', 'female', 'married', 'south', 'bigcity', 'smllcity', 'service', 'educ']
xtrain, xtest, ytrain, ytest = train_test_split(d[features], d.wage, test_size=0.3, random_state=42)
model = LinearRegression().fit(xtrain, ytrain)
print(f'@RMSE[{mean_squared_error(ytest, model.predict(xtest)) ** 0.5:.2f}]')
""",
    77: """import pandas as pd
d = pd.read_csv('microsoft.csv')
d['Date'] = pd.to_datetime(d.Date, format='%d-%b-%y')
means = d.groupby(d.Date.dt.to_period('M')).Close.mean()
period = means[means.eq(means.max())].index.max()
print(f'@Highest_Monthly_Average_Close_Price[{period.month}, {period.year}, {means[period]:.2f}]')
""",
    109: """import pandas as pd
from scipy.stats import ttest_ind
d = pd.read_csv('test_Y3wMUE5_7gLdaTN.csv')
graduate = d.loc[d.Education.eq('Graduate'), 'LoanAmount'].dropna()
other = d.loc[d.Education.eq('Not Graduate'), 'LoanAmount'].dropna()
p = ttest_ind(graduate, other, equal_var=True).pvalue
print(f'@graduate_mean_loan[{graduate.mean():.2f}]')
print(f'@not_graduate_mean_loan[{other.mean():.2f}]')
print('@significance[' + ('significant' if p < 0.05 else 'no significant') + ']')
""",
    118: """import pandas as pd
from sklearn.linear_model import LinearRegression
d = pd.read_csv('2015.csv')
x = d[['Economy (GDP per Capita)']]
y = d['Health (Life Expectancy)']
r2 = LinearRegression().fit(x, y).score(x, y)
print(f'@coefficient_determination[{r2:.2f}]')
print('@model_fit[' + ('good fit' if r2 >= 0.7 else 'poor fit') + ']')
""",
    133: """import csv
from statistics import median
with open('titanic.csv', newline='') as f:
    rows = list(csv.DictReader(f))
ages = [float(r['Age']) for r in rows if r['Age']]
retained = [r for r in rows if r['Cabin']]
print(f'@row_count[{len(retained)}]')
print(f'@median_age[{median(ages):.1f}]')
""",
    137: """import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.linear_model import LogisticRegression
d = pd.read_csv('titanic.csv')
x = pd.DataFrame({'IsAlone': (d.SibSp + d.Parch).eq(0).astype(int)})
xtrain, xtest, ytrain, ytest = train_test_split(x, d.Survived, test_size=0.3, random_state=42)
model = LogisticRegression(class_weight='balanced').fit(xtrain, ytrain)
print(f'@model_score[{model.score(xtest, ytest):.2f}]')
""",
    142: """import pandas as pd
from scipy.stats import pearsonr
d = pd.read_csv('election2016.csv')
x = d['diff'].str.replace(',', '', regex=False).astype(float)
y = d['per_point_diff'].str.replace('%', '', regex=False).astype(float)
r, p = pearsonr(x, y)
kind = 'none' if p >= .05 else ('linear' if abs(r) >= .5 else 'nonlinear')
print(f'@correlation_coefficient[{r:.2f}] @p_value[{p:.4f}] @relationship_type[{kind}]')
""",
    177: """import pandas as pd
from scipy.stats import mannwhitneyu
d = pd.read_csv('titanic.csv')
first = d.loc[d.Pclass.eq(1), 'Age'].dropna()
third = d.loc[d.Pclass.eq(3), 'Age'].dropna()
p = mannwhitneyu(first, third, alternative='two-sided').pvalue
print(f'@p_value[{p:.4f}]')
print('@significance[' + ('Yes' if p < 0.05 else 'No') + ']')
""",
}

DA_EXCLUSIONS = [
    {"id": 7, "reason": "LinearRegression used for classification without a specified prediction-to-class threshold."},
    {"id": 23, "reason": "Independent literal reference fails because original Mar.2019/Mar.2020 data include missing values; original question provides no imputation/deletion policy. Reject unspecified preprocessing before candidates; preserve failed reference execution."},
    {"id": 28, "reason": "Normalization method and region encoding/mean are unspecified; requested region mean has no published answer."},
    {"id": 30, "reason": "Previously evaluated task."},
    {"id": 39, "reason": "Natural logarithm is requested on importance scores including nonpositive values; requested transformed mean/std are not finite without an unspecified cleaning rule."},
    {"id": 111, "reason": "CSV already represented by lower eligible ID109."},
    {"id": 124, "reason": "Vaccine-group membership is unspecified for countries using multiple vaccines."},
    {"id": 125, "reason": "Regression significance test specification, including intercept treatment, is absent; prefer fully specified model evaluations."},
    {"id": 133, "reason": "Independent literal program computes all-passenger median28.0, but original label requires36.0. Cabin-filtered median36.0 changes the explicitly requested all-passenger denominator. Exclude fixture mismatch before candidates."},
    {"id": 137, "reason": "Independent program uses the requested balanced class weights, default LogisticRegression and70:30 split seed42, obtains0.64; original published label is0.61. Exclude reference-label mismatch before candidates."},
    {"id": 144, "reason": "CSV already represented by lower eligible ID142."},
]
BC_EXCLUSIONS = [
    {"row_index": 12, "task_id": "BigCodeBench/101", "reason": "Original full tests require live HTTP Boston dataset and expect historical Matplotlib heatmap array shape; retain source unchanged and advance to row13."},
    {"row_index": 132, "task_id": "BigCodeBench/1012", "reason": "Original full tests require a live Google Drive ZIP download; retain source unchanged and advance to row133."},
]


def _fetch(path, url):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(urlopen(url, timeout=90).read())
    return path


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _da_score(case, output):
    private = Path(case["private_dir"])
    source = private / "dabench"
    spec = importlib.util.spec_from_file_location("expanded_da_original", source / "eval_closed_form.py")
    sys.path.insert(0, str(source))
    try:
        evaluator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(evaluator)
    finally:
        sys.path.pop(0)
    label = next(row for row in _jsonl(source / "data/da-dev-labels.jsonl") if row["id"] == case["task_id"])
    # Upstream skips falsey responses. A sentinel keeps the original denominator fixed.
    return evaluator.evaluate_responses([label], [{"id": label["id"], "response": output or "<NO_RESPONSE>"}])[0]


def _test_count(source):
    return sum(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")
               for node in ast.walk(ast.parse(source)))


def prepare(inputs: Path, image: str) -> dict:
    """Return twelve cases; keep test/reference material outside visible_dir."""
    private = Path(inputs) / "static"
    private.mkdir(parents=True, exist_ok=True)
    existing = ROOT / "runs/bench-inputs/cross-domain/dabench"
    for relative in ("data/da-dev-questions.jsonl", "data/da-dev-labels.jsonl", "eval_closed_form.py", "utils/utils.py"):
        target = private / "dabench" / relative
        if not target.exists() and (existing / relative).exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(existing / relative, target)
        _fetch(target, DA_BASE + relative)
    metadata = _fetch(private / "bigcodebench-metadata.json", "https://huggingface.co/api/datasets/bigcode/bigcodebench-hard")
    rows = []
    for start, length in ((0, 100), (100, 48)):
        response = _fetch(private / f"bigcodebench-rows-{start}.json", BC_BASE + f"&offset={start}&length={length}")
        rows.extend(json.loads(response.read_text(encoding="utf-8"))["rows"])
    by_index = {row["row_idx"]: row["row"] for row in rows}
    selected = {str(index): by_index[index] for index in BC_INDICES}
    write_json(private / "bigcodebench-hidden.json", selected)
    catalog = {}
    questions = _jsonl(private / "dabench/data/da-dev-questions.jsonl")
    for identifier in DA_IDS:
        row = next(row for row in questions if row["id"] == identifier)
        assert row["level"] == "hard"
        table = _fetch(private / "dabench/data/da-dev-tables" / row["file_name"], DA_BASE + "data/da-dev-tables/" + quote(row["file_name"]))
        name = f"expanded-dabench-{identifier}"
        visible = private / "visible" / name
        visible.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(table, visible / row["file_name"])
        with table.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            preview = [next(reader) for _ in range(6)]
        write_json(visible / "schema.json", {"filename": row["file_name"], "header_and_first_5_rows": preview})
        reference = private / "references" / f"dabench-{identifier}.py"
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(DA_REFERENCES[identifier], encoding="utf-8")
        catalog[name] = {"benchmark": "infiagent-dabench", "task_id": identifier, "level": "hard", "revision": DA_REV,
                         "image": image, "visible_dir": str(visible), "private_dir": str(private),
                         "reference_file": str(reference), "read_files": ["schema.json"], "system": SYSTEM,
                         "instruction": row["question"] + "\n\nConstraints:\n" + row["constraints"] +
                         "\n\nRequired answer format:\n" + row["format"] +
                         f"\n\nData file: {row['file_name']} in /app. Write solution.py, a complete Python program that reads the CSV "
                         "from its current directory and prints the final answer in the required @name[value] format. "
                         "The evaluator runs python solution.py in /app. Inspect the CSV and verify your program. Preserve the supplied CSV."}
    # Preserve independently written rejected references for audit.
    for identifier in (23, 133, 137):
        rejected = private / "references" / f"dabench-{identifier}.py"
        rejected.write_text(DA_REFERENCES[identifier], encoding="utf-8")
    for index in BC_INDICES:
        row = by_index[index]
        assert row["task_id"] not in {"BigCodeBench/13", "BigCodeBench/399", "BigCodeBench/765"}
        name = "expanded-bigcode-" + row["task_id"].split("/")[1]
        visible = private / "visible" / name
        visible.mkdir(parents=True, exist_ok=True)
        (visible / "TASK.txt").write_text(row["instruct_prompt"], encoding="utf-8")
        catalog[name] = {"benchmark": "bigcodebench-hard", "task_id": row["task_id"], "revision": "v0.1.4",
                         "image": image, "visible_dir": str(visible), "private_dir": str(private),
                         "row_index": index, "read_files": ["TASK.txt"], "system": SYSTEM,
                         "instruction": row["instruct_prompt"] + "\n\nWrite the complete original function and all necessary imports/constants in /app/solution.py. "
                         "The evaluator imports this file and runs the original hidden unittest suite. You may run your own checks."}
    # Useful source hashes do not depend on machine paths or candidate outputs.
    sources = []
    for path in sorted((private / "dabench").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            relative = path.relative_to(private / "dabench").as_posix()
            sources.append({"path": path.relative_to(private).as_posix(), "url": DA_BASE + quote(relative, safe="/"), "sha256": _digest(path)})
    for start in (0, 100):
        path = private / f"bigcodebench-rows-{start}.json"
        sources.append({"path": path.name, "url": BC_BASE + f"&offset={start}&length={100 if start == 0 else 48}", "sha256": _digest(path)})
    manifest = {"dabench_revision": DA_REV, "bigcodebench_split": "v0.1.4",
                "bigcodebench_observed_repository_sha": json.loads(metadata.read_text(encoding="utf-8"))["sha"],
                "selection_declared_before_candidates": True, "candidate_results_used_for_selection": False,
                "dabench_rule": "Ascending hard question IDs, exclude prior tasks and ambiguous/nonfinite/unreproducible fixtures, one per distinct CSV.",
                "bigcodebench_anchor_rows": BC_ANCHORS, "bigcodebench_rule": "Forward scan from each evenly spaced anchor, skip live-network or invalid original-reference fixtures, deduplicate.",
                "dabench_selected_ids": DA_IDS, "bigcodebench_selected_rows": BC_INDICES,
                "exclusions": {"infiagent-dabench": DA_EXCLUSIONS, "bigcodebench-hard": BC_EXCLUSIONS},
                "dependencies_added": ["matplotlib==3.10.7", "seaborn==0.13.2", "requests==2.32.5", "statsmodels==0.14.5", "beautifulsoup4==4.14.2"],
                "sources": sources,
                "upstream_scoring_limit": "DABench grades only common_answers keys; some requested fields have no original label. All original labeled fields are retained. Empty output is scored with a sentinel to retain the denominator."}
    write_json(private / "selection.json", manifest)
    write_json(private / "cases.json", catalog)
    return catalog


def grade(case, directory: Path, container: str, oracle: bool = False) -> dict:
    """Grade /app/solution.py against original labels/tests; leave container owned by caller."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    private = Path(case["private_dir"])
    if case["benchmark"] == "infiagent-dabench":
        if oracle:
            reference = Path(case["reference_file"])
            shutil.copyfile(reference, directory / "independent-reference.py")
            docker("cp", reference, f"{container}:/app/solution.py")
        result = execute(container, "python solution.py", timeout=180)
        write_json(directory / "execution.json", result)
        judged = _da_score(case, result["output"])
        write_json(directory / "original-evaluator.json", judged)
        correctness = judged["correctness"]
        assert correctness
        passed = sum(correctness.values())
        reward = int(result["exit"] == 0 and passed == len(correctness))
        tests = {"tests": len(correctness), "passed": passed, "failed": len(correctness) - passed, "errors": int(result["exit"] != 0)}
    else:
        rows = json.loads((private / "bigcodebench-hidden.json").read_text(encoding="utf-8"))
        row = next(row for row in rows.values() if row["task_id"] == case["task_id"])
        expected = _test_count(row["test"])
        assert expected > 0
        if oracle:
            reference = directory / "original-canonical.py"
            reference.write_text(row["complete_prompt"] + row["canonical_solution"], encoding="utf-8")
            docker("cp", reference, f"{container}:/app/solution.py")
        hidden = directory / "original-tests.py"
        hidden.write_text(row["test"], encoding="utf-8")
        docker("cp", hidden, f"{container}:/tmp/expanded-original-tests.py")
        runner = directory / "original-unittest-runner.py"
        runner.write_text('''import json, traceback, unittest
namespace = {"__name__": "expanded_candidate"}
exec(compile(open('/tmp/expanded-original-tests.py').read(), '/tmp/expanded-original-tests.py', 'exec'), namespace)
suite = unittest.TestSuite()
for value in list(namespace.values()):
    if isinstance(value, type) and issubclass(value, unittest.TestCase) and value is not unittest.TestCase:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(value))
expected = suite.countTestCases()
try:
    exec(compile(open('/app/solution.py').read(), '/app/solution.py', 'exec'), namespace)
except BaseException:
    traceback.print_exc()
    report = dict(tests=expected, passed=0, failed=0, errors=expected, skipped=0, reward=0, status="candidate_import_error")
else:
    class MethodResult(unittest.TextTestResult):
        passed = 0
        def addSuccess(self, test):
            self.passed += 1
            super().addSuccess(test)
    result = unittest.TextTestRunner(verbosity=2, resultclass=MethodResult).run(suite)
    # A method can fail and then also error during tearDown. Count each method once.
    def methods(records):
        return {getattr(test, 'test_case', test) for test, _ in records}
    errors = methods(result.errors)
    failed = methods(result.failures) - errors
    report = dict(tests=result.testsRun, passed=result.passed, failed=len(failed), errors=len(errors),
                  skipped=len(methods(result.skipped) - failed - errors),
                  reward=int(result.wasSuccessful() and result.testsRun == expected and expected > 0))
open('/tmp/expanded-unittest-result.json', 'w').write(json.dumps(report))
''', encoding="utf-8")
        docker("cp", runner, f"{container}:/tmp/expanded-original-runner.py")
        # Remove only prior grader output; a timed-out new run must not reuse an old result.
        docker("exec", container, "rm", "-f", "/tmp/expanded-unittest-result.json")
        result = execute(container, "MPLBACKEND=Agg python /tmp/expanded-original-runner.py", timeout=240)
        write_json(directory / "execution.json", result)
        copied = docker("cp", f"{container}:/tmp/expanded-unittest-result.json", directory / "original-unittest.json", check=False)
        if copied.returncode:
            tests = {"tests": expected, "passed": 0, "failed": 0, "errors": expected, "skipped": 0, "reward": 0, "status": "verifier_did_not_complete"}
        else:
            tests = json.loads((directory / "original-unittest.json").read_text(encoding="utf-8"))
        reward = int(result["exit"] == 0 and tests["reward"])
    report = {"benchmark": case["benchmark"], "task_id": case["task_id"], "revision": case["revision"],
              "reward": reward, "resolved": bool(reward), "tests": tests, "verifier_exit": result["exit"], "oracle": oracle}
    write_json(directory / "grade.json", report)
    return report
