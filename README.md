![Hermes Quality Router: one chat, different models for the work they do best](docs/banner.png)

# Hermes Quality Router

Ask [Hermes Agent](https://github.com/NousResearch/hermes-agent) to fix a bug. A local model can write the patch and Claude can review it, all without switching your main chat model.

Quality Router is an open-source plugin. Use the Codex and Claude preset or mix your own subscriptions, APIs and local models.

[Install](#install) · [Model setup](#use-your-own-models) · [Desktop preview](#pick-a-mode-for-this-chat) · [Auto test results](#how-reliable-is-auto)

## What the router does

The Codex and Claude preset checks **how much time is left before your limits reset**. An offline test simulated 82% weekly GPT usage and 40% usage for both Claude limits (session and weekly). With three days until the GPT reset, the preset chose Sonnet. With one hour left, it chose Sol for the same Professional task. [How the preset decides](GUIDE.md#how-the-preset-handles-usage-limits)

| Feature | What you can do |
| --- | --- |
| [Nine specialist roles](GUIDE.md#which-model-does-what) | Assign models to coding, screenshots, writing, quick edits, independent review, final drafts, technical decisions, bulk classification and data extraction. |
| Per-chat modes | Pin a mode or let Auto choose per message. Ask for a second opinion just for one task. |
| [Fallbacks](GUIDE.md#use-your-own-models) | The preset can try Opus if Fable is out of quota. Unassigned custom roles use your default worker when allowed. |
| [Desktop history](GUIDE.md#chat-controls-and-desktop) | See which model the router chose, which one ran and when your subscriptions reset. |
| Spending controls | Enable metered workers for one chat. They stay off by default in others. |
| [Weekly OpenRouter tests](GUIDE.md#optional-openrouter-workers-in-the-built-in-preset) | Compare models on sample classification and extraction tasks. A replacement must win twice in a row. This paid preset option is off by default. |

## Install

You need Hermes Agent 1.0.2 or later on Linux or macOS, Git, Python 3 and `delegate_task` enabled. The plugin runs with the [same permissions as Hermes](GUIDE.md#data-and-permissions).

For the default profile, run:

```sh
hermes plugins install JediPieHut/hermes-quality-router --enable
```

```sh
python3 "${HERMES_HOME:-$HOME/.hermes}/plugins/quality-router/setup_quality_router.py" --enable-backend
```

## Use your own models

- **Codex and Claude:** Keep the [built-in preset](GUIDE.md#which-model-does-what). Sign in to Codex for the default worker. Claude roles need access to the experimental Claude subscription provider.
- **Your own providers:** Merge the [local](examples/local.yaml), [OpenRouter](examples/openrouter.yaml) or [mixed](examples/mixed.yaml) example into `config.yaml` (find it with `hermes config path`). [Configure credentials in Hermes](https://hermes-agent.nousresearch.com/docs/integrations/providers). No subscription required.

Restart Hermes and any connected gateway when idle. Send a message in a new chat, then enter `/quality`. You should see Auto with metered workers off.

For custom paid APIs, set `allow_metered: true` in your custom configuration, then enter `/quality metered` in the chat. Use `/quality subscriptions` to switch paid workers off again.

Set spending limits with your provider. Custom routes have no built-in cap. The chat switch does not cover your main model. [What providers receive](GUIDE.md#data-and-permissions)

## Pick a mode for this chat

| Mode | When to use it |
| --- | --- |
| Auto | Let Hermes choose using local rules for English requests. |
| Everyday | Answer a quick question or make a small edit. |
| Professional | Fix a bug, run tests and ask for an independent review. |
| Exceptional | Give a specialist a short brief for the final draft or concept. |

Try `/quality professional`, then ask:

> Fix the CSV export bug and add a unit test. Get a second opinion on the patch.

Your main model decides whether to delegate. Switch back with `/quality auto` or use the control beside the message box in Hermes Desktop.

<details>
<summary>Compare the subscription preset and a custom setup in Desktop</summary>

<img src="docs/panel.png" width="310" alt="Preset showing subscription usage, reset times and recent runs"> <img src="docs/custom.png" width="310" alt="Custom setup showing assigned models and the switch to skip metered routes">

Sample data. Desktop controls require an existing chat on the default profile.

</details>

## How reliable is Auto?

“Is a ladybird a bug?” gets Professional. Change “bug” to “insect” and Auto picks Everyday. The default rules can mistake a word for a coding task. If you already know which mode you want, pin it with `/quality professional` or `/quality everyday`.

On 120 synthetic English requests set aside for testing, the default rules matched 46 labels. The experimental rules matched 61. But when the same task appeared in two different wordings, the revised rules picked the same mode for just 22 of 30 pairs, down from 28. The revised classifier stays on a separate branch.

The test measured mode selection. It did not measure answer quality, production accuracy or savings.

[Read the case study](https://github.com/JediPieHut/hermes-quality-router/blob/19d9eb49e4bdf88704bb858b4cc889ef30dd016e/evaluation/case-study.md) · [See the errors](https://github.com/JediPieHut/hermes-quality-router/blob/19d9eb49e4bdf88704bb858b4cc889ef30dd016e/evaluation/results.md) · [Reproduce the comparison](https://github.com/JediPieHut/hermes-quality-router/blob/19d9eb49e4bdf88704bb858b4cc889ef30dd016e/evaluation/README.md)

To check the built-in preset’s routing rules without calling any models, run this from the repository root:

```sh
python3 -BS -m unittest test_routing_contracts
```

The [48 routing cases and two alias checks](test_routing_contracts.py) run in CI. They cover reset times, missing or stale usage, explicit requests and the subscriptions-only switch.

[Setup guide](GUIDE.md) · [Desktop controls](GUIDE.md#chat-controls-and-desktop) · [Report a routing issue](https://github.com/JediPieHut/hermes-quality-router/issues/new/choose) · [Contribute](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT licence](LICENSE)