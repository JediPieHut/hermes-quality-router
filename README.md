![Hermes Quality Router: one chat, different models for the work they do best](docs/banner.png)

# Hermes Quality Router

[Hermes Agent](https://github.com/NousResearch/hermes-agent) is an open-source AI agent from Nous Research. It runs on your own computer or server and can hand tasks to other AI models as subagents.

In a long agent session, switching models means sending the whole conversation again. Things get lost along the way and it gets expensive. So I keep one main model on the thread and send each task to the model that suits it, as a subagent. I gave that problem to GPT-6.3 Astra and it built this plugin. *Brooke Whatnall ([JediPieHut](https://jedipiehut.com/))*

Then I tested a revised set of rules on 120 synthetic requests that AI agents wrote and labelled. They matched 61 labels, up from 46. But when the same request was worded two ways, they picked the same mode for only 22 of 30 pairs, down from 28. If I ask for the same thing twice, I want the same mode both times, so I kept the original rules as the default and left the revised ones on a separate branch. [How I tested it](#how-reliable-is-auto)

Quality Router is an open-source plugin for Hermes. Use the Codex and Claude preset or mix your own subscriptions, APIs and local models.

[Install](#install) · [Model names](#the-names-in-this-readme) · [Status](#status) · [Model setup](#use-your-own-models) · [Desktop preview](#pick-a-mode-for-this-chat) · [Auto test results](#how-reliable-is-auto)

## The names in this README

| Name | What it is |
| --- | --- |
| Sol, Terra, Astra | OpenAI GPT models: GPT-6.2 Sol, GPT-6.1 Terra and GPT-6.3 Astra. |
| Haiku, Sonnet, Opus, Fable | Anthropic Claude models: Claude Haiku 5.5, Sonnet 5.5, Opus 5.5 and Fable 5.2. |
| Codex | OpenAI's coding tool. The preset uses the Codex sign-in to reach the GPT models on a ChatGPT plan. |
| Subagent | A separate model run that does one task and reports back to the main chat. |
| Roles | The jobs a subagent can be given, such as `reason` (code and analysis), `review` (a second opinion) or `finish` (final drafts). There are [nine roles](GUIDE.md#which-model-does-what), each with its own model. |
| Modes | Auto, Everyday, Professional and Exceptional. A mode sets how much effort the chat gets. |

## What the router does

The Codex and Claude preset checks how much of each subscription allowance is used and **how long until it resets**.

Here is one example. It comes from a simulated test, not from real usage. A Professional coding task normally goes to Sol. In the test, 82% of the weekly GPT allowance was used and both Claude limits (session and weekly) sat at 40%.

- With three days until GPT reset, the router sent the task to Claude Sonnet to save what was left of GPT.
- With one hour to go, it sent the same task to Sol. The GPT allowance was about to refill anyway. The cut-off is 12 hours before the reset.

[How the preset decides](GUIDE.md#how-the-preset-handles-usage-limits)

| Feature | What you can do |
| --- | --- |
| [Nine specialist roles](GUIDE.md#which-model-does-what) | Assign models to coding, screenshots, writing, quick edits, independent review, final drafts, technical decisions, bulk classification and data extraction. |
| Per-chat modes | Pin a mode or let Auto choose per message. Ask for a second opinion just for one task. |
| [Fallbacks](GUIDE.md#use-your-own-models) | The preset can try Opus if Fable is out of quota. Unassigned custom roles use your default worker when allowed. |
| [Desktop history](GUIDE.md#chat-controls-and-desktop) | See which model the router chose, which one ran and when your subscriptions reset. |
| Spending controls | Enable metered workers for one chat. They stay off by default in others. |
| [Weekly OpenRouter tests](GUIDE.md#optional-openrouter-workers-in-the-built-in-preset) | Compare models on sample classification and extraction tasks. A replacement must win twice in a row. This paid preset option is off by default. |

## What a routing decision looks like

Here is one real entry from my routing log. The main chat asked for a second opinion, which goes to Opus in the preset. Claude usage was high, so the router gave the task to Sol instead. The log never stores message text. I removed the chat ID and wrote the time out in UTC.

```json
{
  "at": "2026-12-12T14:53:50Z",
  "requested": "review",
  "chosen": "reason",
  "model": "gpt-6.2-sol",
  "reason": "Opus is unavailable because usage is high, so Sol is used."
}
```

## Status

It is brand new. I posted it on 13 December 2026 and so far I am the only one using it. The request to add it to the Hermes plugin catalogue ([#168765](https://github.com/NousResearch/hermes-agent/pull/168765)) is still open.

Between 12 and 14 December, my main chat handed off 269 tasks. The router moved 36 of them to a different model to save allowance. Each time Claude usage was high, so Sol took the task.

Running Fable as the main model and firing off more subagents can work out cheaper than a long session in one model. That is my experience so far, not a measurement. <!-- [TODO: usage number] -->

What I would change: more testing. Right now that means the routing checks in CI and my own chats.

## Install

You need Hermes Agent 1.0.2 or later on Linux or macOS, Git, Python 3 and `delegate_task` enabled. The plugin runs with the [same permissions as Hermes](GUIDE.md#data-and-permissions).

For the default profile, review the [v0.2.2 source](https://github.com/JediPieHut/hermes-quality-router/tree/v0.2.2) and install that exact commit:

```sh
sha=$(git ls-remote --exit-code https://github.com/JediPieHut/hermes-quality-router.git refs/tags/v0.2.2 | cut -f1)
hermes plugins install JediPieHut/hermes-quality-router --ref "${sha:?Release tag not found}" --enable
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

### Subscriptions and provider terms

The router does not sign you in, share accounts or add any access you do not already have. It sends work through the providers you have set up in Hermes: your own subscriptions, API keys or local models. The built-in preset uses a Codex sign-in and an experimental Claude subscription provider. Each provider sets its own terms for how a subscription or API key may be used, including through third-party tools. You are responsible for staying within those terms. If you are not sure a subscription allows this, use an API key or a local model instead.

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