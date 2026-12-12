# Contributing to Quality Router

The most useful bug report is a routing decision you disagree with. Give us a made-up request that triggers it, the mode, the route you expected and the route you got. If a reset was close, include the approximate time left. Please leave your actual chat, account screenshots and logs out of the issue.

## Good places to start

- **Language support.** Auto uses English phrases. Add examples where a quote or a negation should *not* change the route, as well as examples that should.
- **A new specialist.** Explain which task it handles better and which model should take over when usage is unknown. A higher leaderboard score alone does not tell us that.
- **Benchmark cases.** Write short synthetic documents with a single checkable answer. Include a correction, a distracting date or an ID with a leading zero. Never use real customer records.
- **Desktop.** Try a narrow window, a larger font or two chats with different modes. Check keyboard navigation and the subscriptions switch.

## Run the tests

Fork the repo, clone your fork and work on a branch. Use a disposable environment. The test suite needs neither API keys nor a logged-in provider. Do not run `weekly_openrouter.py` as a test: it is a separate, paid operation.

With Python 3.14, Git and Node 22.22.1, from the project root on Linux or macOS:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
```

```sh
scratch=$(mktemp -d)
git clone --depth 1 --branch v1.0.2 https://github.com/NousResearch/hermes-agent.git "$scratch/hermes"
mkdir -p "$scratch/profile"
HERMES_HOME="$scratch/profile" PYTHONPATH="$scratch/hermes" python -m unittest discover
```

```sh
node --test test_ui.mjs
```

For changes to the manifest or registration, also run this from a Hermes installation:

```sh
hermes plugins validate . --install-deps
```

## Send a pull request

Keep it focused. Describe one before-and-after example and include the tests you ran. For a routing change, show the normal case, an exhausted allowance and missing usage data. For UI work, include a screenshot with sample data. Disclose new permissions, network requests and data storage. No new metered behaviour by default.

Contributions use the [MIT licence](LICENSE). For a security issue, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.
