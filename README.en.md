# ContextSeed

**A personal context system you own, across models, apps, devices, and time.**

Put simply, it is a folder on your computer that lets different AI assistants carry on with the same piece of work. Every assistant you use reads it and writes to it: how far things got, **which of your words still stand, which road turned out to be a dead end, and what you have not agreed to yet.**

Over time it can also grow into a knowledge base you can read yourself, showing what you thought back then and why it changed.

[中文](README.md) · [Our trade-offs](#our-trade-offs) · [Two examples](#two-examples) · [Three steps](#get-started-in-three-steps) · [How it works](#how-it-works) · [When not to use it](#when-not-to-use-it) · [Where it stands](#where-it-stands)

> The detailed documents linked from this page are currently in Chinese. Your assistant can read them and set everything up in your language.

## Our trade-offs

When something takes several days, you change your mind, try things that fail, and stop to wait for people. ContextSeed is designed around that. Every choice has a cost, so both are listed here:

- **It focuses on where a matter stands now.** A new decision states which earlier one it replaces, and failed attempts are kept, so the next assistant sees both before it starts. The cost: the assistant takes an extra step to file what you said under the right matter.
- **What you have not agreed to is never treated as agreed.** If you say “that plan looks good” but not “go ahead”, the card says it is waiting for your confirmation, and any other assistant will ask you first too. The cost: you may get an extra question now and then.
- **Your words, paraphrases, and guesses are kept apart.** You can go back to the source when in doubt. The cost: records get longer, so assistants read only the summary first and dig deeper when needed.
- **What the work needs is written down right away; long-term understanding is sorted out later.** Progress, decisions, failed attempts, and next steps go onto the task card as you talk, and handovers rely mainly on that card. Preferences and changes of mind are distilled into the knowledge base some time later. The cost: the knowledge base runs a step behind.
- **Plain text, on your own computer.** No account and no database. If you stop using ContextSeed, the files still open. The cost: there is no vector search yet. It looks up keywords, so a different wording may miss. We will keep improving this.
- **The first setup takes a little more effort so that later use is smooth.** The assistant asks everything you need to decide in one go, then sets things up your way. The cost: some extra time and tokens the first time.

## Two examples

The stories are fictional, and actual replies depend on the assistant you use.

### Engineering: halfway through a fix, you switch assistants

Yesterday you used Claude Code to look into “large file uploads fail”. Raising the program’s timeout did not help. The cause turned out to be a size limit on the gateway, and changing it fixed the test environment. You first said “let’s change production tonight too”, then corrected yourself: “Leave production alone for now. Change it after Friday’s release.”

Today you open Codex and only say: “Carry on with that upload problem.”

Codex reads the task card for this matter first, so it can pick up like this:

> The cause is known: the gateway limits file size. Raising the timeout was tried and did not help. The test environment is fixed, and you said production waits until after Friday’s release. I’ll write up the production change and the rollback steps now, without running them.

It can do that because the card holds three things: **the timeout is ruled out, “change production tonight” was replaced by what you said next, and the production change still needs your go-ahead.**

### Everyday life: the plan changed a few times and you are waiting for a reply

You ask an assistant to help plan a trip with your parents. First it was going to be a mountain hike. Then your mother’s knee started hurting, so it became the seaside, with less walking. You found a hotel with a lift, but your sister does not know yet when she can take leave, so you said: “Don’t book yet.”

A week later, in a different assistant, you ask: “How’s the trip going?”

It reads the trip’s task card first, so it can answer:

> It’s the seaside now, because your mother’s knee is bothering her and she needs to walk less. You liked the hotel with the lift. It isn’t booked, because you’re waiting for your sister to confirm dates. Has she got back to you?

The card records **why it became the seaside, “don’t book yet”, and who you are waiting for**, so you do not have to explain it all again.

## Get started in three steps

You need Python 3.11 or later, and an AI assistant that can read and write local files and run commands, such as Claude Code, Codex, or Gemini CLI. It is confirmed to work in Claude Code. The other two can be connected but have not been fully tried yet.

**1. [Download](https://github.com/kunkun008/ContextSeed/releases)** it, unzip it into a new folder, and open that folder with your assistant.

**2. Send your assistant this:**

> Read SETUP.md and help me install ContextSeed in English. Ask me about everything I need to decide first, and wait for my answers before doing anything.

For now it asks whether you want a long-term knowledge base, whether to keep original conversations, and which folders it should work in. If conversations are to be exported, it also asks which ones. More options may add more questions later. All of it is up to you and can be changed afterwards.

**3. Try it with something real you are working on.** Pick something unfinished and talk to your assistant as usual: how far it got, what is decided, what should be left alone for now. Then open a new conversation and ask: “Where does this stand, and what should happen next?” If the answer is right, you are connected.

Do not make something up just to test it. Made-up content gets recorded too, and will mix with your later records.

Adding another assistant does not need a second installation. Connect it to the same folder, as described in [Setup](SETUP.md).

## How it works

You talk as usual and learn no commands. The assistants do the recording and the looking up.

![You talk with your assistant, which keeps task cards as you go. Every so often the cards and original conversations are distilled into the knowledge base, and the essentials go onto a one-page overview that the next assistant reads first](docs/images/how-it-works.svg)

*The labels in this diagram are in Chinese.*

- **Task cards are like fast thinking.** Written while working: how far it got, what is decided, what was tried and failed, what comes next. Most of what a handover needs is here.
- **The knowledge base is like slow thinking** (optional). Sorted out every so often: recurring preferences, firm limits, and changes of mind become short pages, for assistants and for you.
- **Original conversations are the evidence** (optional). Whatever was missed while talking can be recovered from them. Only conversations from OpenMausBot, an app for managing several AI assistants, can be exported automatically today.

![The knowledge base opened in Obsidian: a short page on the left, links between pages on the right. Fictional content](docs/images/obsidian.png)

You can open and edit everything in Obsidian or any text editor.

The [design notes](docs/DESIGN.md) explain what is behind this without any code: why there are two separate stores, how assistants read a little first and more only when needed, and how outdated content is kept from overwriting newer progress.

## Why it exists

I started using ChatGPT in 2022, yet today I can only find conversations from 2025 onwards in it. The way I use AI kept changing as well: first web chats, then assistants built into editors, then ones that act on their own like OpenClaw and Codex, and now personal assistants like GrokBot and Muse. Each switch cut off whatever I had built up before.

I did not want these records tied to any single app, so I made ContextSeed. It is not only for AI: years later you can look back and see what you thought at the time, and why it changed.

> Help tomorrow’s AI understand who you were, and help your future self see how you became who you are.

[The full vision and principles](docs/VISION.md)

## When not to use it

- **You use one assistant and only want it to remember a few preferences**: its built-in memory is enough, and simpler.
- **You want everything recorded automatically, or want to find things without remembering the wording**: ContextSeed does neither today.
- **You mostly chat on the web or in a phone app**: those cannot be connected yet.

If you use several assistants, and your work tends to run over days with changes of mind and waiting in between, that is what ContextSeed is for.

## Where it stands

**Works now**: carrying on across conversations and assistants; a long-term knowledge base; looking up which decision in the knowledge base stood on a given date; several assistants sharing one library; syncing between devices through your own private Git repository.

**Not done yet**: exporting conversations from Codex, Claude Code, Cursor, Gemini, and ChatGPT; connecting web and phone apps; search by meaning; a task board; small-team collaboration; other kinds of devices that may come along.

The base library will stay small, and most new features will be optional plugins. See [all features](docs/FEATURES.md) for the full list.

![Pixel office board: each desk is one matter, showing at a glance who is working and who is waiting for you](docs/images/office.png)

*A prototype of the board with fictional tasks. It is not included in the current package.*

## Before you start

- This is a preview. Assistants may miss things or forget to look them up, so check anything important yourself.
- Records stay on your computer by default, without extra encryption. Whatever an assistant reads is sent to the model service it uses.
- Do not record passwords, keys, or ID numbers. Common formats are blocked, but not every one will be recognised.
- Do not push your records to a public repository.

[Design notes](docs/DESIGN.md) · [Vision](docs/VISION.md) · [All features](docs/FEATURES.md) · [Setup](SETUP.md) · [Command guide](GUIDE.md) · [Testing](TESTING.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
