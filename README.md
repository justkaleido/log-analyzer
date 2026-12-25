# Test-failure log analyzer

Upload a test log and get back which tests failed, where, and a likely reason why.

A rule-based parser finds the failures. Claude then explains them, and every log line it quotes is
checked against the real log, so invented evidence is flagged.

## Run it

You need Docker. The AI part also needs an [Anthropic API key](https://platform.claude.com/), which is
billed per use. Without a key you still get the failures, just no explanation.

```bash
cp .env.example .env        # then put your key in .env
docker compose up --build
```

Open <http://localhost:8000/docs>, choose **POST /analyze**, then **Try it out**, and upload a file. Or:

```bash
curl -F file=@tests/samples/pytest_failures.txt http://localhost:8000/analyze
```

In Windows PowerShell, type `curl.exe` instead of `curl`.

Add `?explain=false` to the address to skip the AI call.

## What it can read

| Input | Test names | How to make it |
|---|---|---|
| pytest output, any `--tb` style | yes | `pytest > log.txt` |
| JUnit XML | yes | `pytest --junitxml=report.xml`; most other test tools can write it too |
| Bare Python or Java stack traces | no | any log |

UTF-16 files from PowerShell, colored output and raw GitHub Actions logs also work. The size limit is 5 MB.

## What you get back

| Field | Meaning |
|---|---|
| `outcome` | `failures_found`, `passed` or `unrecognized` |
| `failures` | One entry per failure: test name, error, file, line and the matching part of the log |
| `warnings` | For example, when pytest reports more failures than were found |
| `analysis.status` | `done`, `skipped` (no key, turned off, or nothing to explain) or `failed` |
| `analysis.explanations` | Category, likely cause, suggested fix, and the log lines that support them |
| `trusted` | `false` if the AI quoted a line that is not in the log, or quoted nothing |

`trusted: true` means the quotes are real. It does not prove the explanation is right, so still check it.

## How it works

```mermaid
flowchart LR
    U[Log file] --> D[decode.py<br/>encoding, colors]
    D --> P[parser.py<br/>finds failures]
    P --> R[redact.py<br/>hides secrets]
    R --> G[explain.py<br/>groups same errors]
    G --> C[Claude API]
    C --> K[explain.py<br/>checks the quotes]
    K --> J[JSON report]
    R --> J
```

- **Rules find failures, AI only explains them.** The list of failures does not depend on the AI, so it is
  repeatable, free, and still there when the AI service is down.
- **"Nothing found" is not "passed".** A log counts as passed only if it shows that tests ran and none failed.
- **Same error, one explanation.** If 200 tests fail at the same line with the same message, the AI is asked once.
- **At most 500 failures are listed and two logs are read at a time.** This keeps memory use within limits.
- **At most 10 different errors go to the AI per upload.** The report says so when there were more.

## Before you upload a real log

Parts of the log are sent to Anthropic unless you use `?explain=false`. Common secrets such as passwords,
tokens and private keys are hidden first, but no pattern catches everything. Check your company's rules
before uploading work logs. The API has no login, so the compose file only opens it to your own computer.

## Run it on a local Kubernetes cluster

You need Docker, [kind](https://kind.sigs.k8s.io/) and `kubectl`.

```bash
kind create cluster
docker build -t log-analyzer:0.1.0 .
kind load docker-image log-analyzer:0.1.0      # the cluster cannot see your local images

# Optional: turns on the AI explanation. .env must contain your key.
kubectl create secret generic log-analyzer --from-env-file=.env

kubectl apply -f k8s/
kubectl rollout status deployment/log-analyzer
kubectl port-forward service/log-analyzer 8000:80
```

Then open <http://localhost:8000/docs>. If docker compose is still running, stop it first, because it uses the
same port. To remove everything, run `kind delete cluster`.

- **Two copies** run behind one Service, so one can be replaced while the other answers.
- **Updates wait for running requests**, because an AI answer can take minutes.
- **The key is a Secret made by command**, not a file in this repository.
- After changing the ConfigMap or the Secret, run `kubectl rollout restart deployment/log-analyzer`.
  Running copies do not pick up the change by themselves.

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Turns on the AI explanation |
| `ANALYZER_MODEL` | `claude-opus-5-6` | Which Claude model to use |

## Develop

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
uvicorn app.main:app --reload
```

The tests use a local stand-in for the Claude API, so they are free and need no key. They cover the code
around the AI, not the quality of its answers.
