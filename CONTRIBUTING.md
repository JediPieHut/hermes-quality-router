# Contributing to Quality Router

If Hermes chose the wrong model, [show us a request that reproduces it](https://github.com/brookewhatnall/hermes-quality-router/issues/new/choose). Use made-up data. Include the mode, the model you expected and the one that ran. If a reset was close, mention roughly how long was left. Leave out real chats, account screenshots and logs.

## Good places to start

- Try Auto in another language. Include a request that should change the mode and a quoted or negated version that should not.
- Suggest a specialist. Show a task it handles better and which model should take over if usage data is missing.
- Write a benchmark case with one checkable answer. Try a corrected date or an ID with a leading zero. Never use real customer records.
- Test Desktop in a narrow window or with a larger font. Try the keyboard controls and check that two chats can keep different modes and spending settings.

## Run the tests

Fork the repo, clone your fork and work on a branch. Use a disposable environment. The tests run without API keys or a provider login. Do not run `weekly_openrouter.py` as a test: it is a separate, paid operation.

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