![Hermes Quality Router: one chat, different models for the work they do best](docs/banner.png)

# Hermes Quality Router

A local model can fix a CSV export bug and a model on OpenRouter can review the patch. Quality Router lets [Hermes Agent](https://github.com/NousResearch/hermes-agent) delegate both jobs without switching your main chat model.

## Install

You need Hermes Agent 1.0.2 or later on Linux or macOS, Git, Python 3 and `delegate_task` enabled. The plugin runs with the [same permissions as Hermes](GUIDE.md#data-and-permissions).

For the default profile, run:

```sh
hermes plugins install brookewhatnall/hermes-quality-router --enable
```

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --enable-backend
```

## Use your own models

Choose a setup before your first task:

- **Codex and Claude:** Keep the [built-in preset](GUIDE.md#which-model-does-what). It checks remaining usage and can switch workers as you approach a limit.
- **Your own providers:** Merge the [local](examples/local.yaml), [OpenRouter](examples/openrouter.yaml) or [mixed](examples/mixed.yaml) example into `config.yaml` (find it with `hermes config path`). [Configure credentials in Hermes](https://hermes-agent.nousresearch.com/docs/integrations/providers). No subscription required.

Restart Hermes and any connected gateway when idle. Send a message in a new chat, then enter `/quality`. You should see Auto with metered workers off.

**Using paid APIs?** Custom metered workers need `allow_metered: true` and `/quality metered` in each chat. Custom routes have no built-in spending cap. Set limits with your provider. `/quality subscriptions` turns metered workers off again. These controls don't cover your main model.

## Pick a mode for this chat

| Mode | When to use it |
| --- | --- |
| Auto | Let Hermes choose a mode for each message. |
| Everyday | Answer a quick question or make a small edit. |
| Professional | Fix a bug, run tests and ask for an independent review. |
| Exceptional | Give a specialist a short brief for the final draft or concept. |

Try `/quality professional`, then ask:

> Fix the CSV export bug and add a unit test. Get a second opinion on the patch.

Your main model decides whether to delegate. In Hermes Desktop, open the control beside the message box to see routing decisions and recorded runs. Switch back with `/quality auto`.

[Setup guide](GUIDE.md) · [Desktop controls](GUIDE.md#chat-controls-and-desktop) · [Report a routing issue](https://github.com/brookewhatnall/hermes-quality-router/issues/new/choose) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT licence](LICENSE)