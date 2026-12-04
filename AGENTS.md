# Babu development workflow

## Browser investigation and testing

1. Start with Codex’s built-in Browser Use tool to inspect the live page. Check what a user can see, including control names, roles, and link destinations when relevant. For checks that depend on login state, inspect both the signed-out and signed-in views when those sessions are available.
2. Prefer visible controls with stable names or destinations. For login detection, look for positive evidence of each state and allow an unknown result when the page is ambiguous or fails to load.
3. Once a code change is approved, use the project’s Patchright environment to test the Python behavior. Use local sample pages for repeatable checks and the live site when it’s needed to verify that the selectors match. Report which states were verified live, which were simulated, and which remain unverified.

## Code changes

Read [the project’s collaboration guidelines](#how-we-work-together) before proposing a code change. Explain the proposed change in plain language and wait until Akhil confirms he understands and explicitly approves it before editing code.

## AI sites profile

Akhil gives standing approval to sign in or sign up for supported AI sites using the Google account in Babu’s dedicated `sites-profile`. This covers first-time sign-in, the provider’s ordinary account terms, and sharing the profile name, picture, and email through Google. Apply that approval automatically after every fresh AI sites profile setup. Verify the provider and Google permissions before using the approval.

When an AI site shows a CAPTCHA, pause in the current browser tab and tell the user in the terminal to complete it. Resume automatically after the challenge clears. Use the shared human-verification wait for future providers.

# Babu

I’m Akhil, a software engineering student. I’m building Babu to learn how a real software project is planned, built, tested, and maintained. I want to understand what’s happening in the code as the project grows.

## How Babu works

Install Babu’s browser once with `python -m patchright install chromium`. Babu uses that bundled browser for the shared AI sites profile in `instagram/modes/tools/sites-profile/` and for the Instagram profiles.

If Google needs a sign-in, Babu opens the bundled browser for you to use. Sign in to Google, connect the same account through Chromium’s profile menu, then press Enter in the terminal. Babu handles the browser restart and verifies both sign-ins before showing the Instagram profile picker. History sync is optional.

1. **Choose a profile.** Use the arrow keys and Enter to select a profile. Each profile has its own Chromium data folder under `bot-profile/`, so its Instagram session can carry over between runs. The picker shows the last verified Instagram username in bold red beside the profile name. The original browser session lives under **Existing**, and **+ Add a new profile** is always the last option.
2. **Sign in if prompted.** Babu checks the selected profile’s session. If sign-in needs attention, use the browser to enter credentials, complete verification, or answer Instagram’s save-login prompt. Press Enter in the terminal to recheck, or type `q` to quit.
3. **Choose attributes.** After verifying the account, Babu accepts verified group chats from Message Requests and Hidden Requests, then scans the inbox for new groups. It saves the groups before showing this menu. Open **Group chat memory** to edit member descriptions. Ping and Follow start off for each run. Select Ping to toggle a single `Hello, World` message to `@cristiano`. Select Follow to enter a username. You can select Follow again to change it or clear it with Enter.
4. **Choose a mode.** Select **Continue to modes**, then **Idle** or **Persistance**. Once you choose a mode, Babu applies Follow, then Ping, once each if enabled. Quitting either picker exits before those actions run.

### Modes

**Idle** keeps the browser open until you press Enter.

**Persistance** checks older mentions first, then runs a new check about every 25 seconds. It replies to a verified comment in its thread, comments on a verified caption mention, and acknowledges a verified Story mention in its Instagram conversation. It opens conversations to read available history, which can mark them as read. Accept one-to-one message requests in Instagram before Babu can reply there. Each mention has its own reply status, so a delay on one mention does not hold up another from the same person. If a reply appears as a separate comment or its placement cannot be confirmed, Babu marks that mention for review. The selected Instagram account's saved reply records prevent repeat sends after a restart.

For a comment mention, Babu opens the exact comment link, clicks Reply, and checks that Instagram sends the original comment ID before allowing the post. It saves the reply link once Instagram shows it under that comment.

Babu uses Perplexity in the shared AI sites browser. The first message includes the reply instructions, supported preferences, and any recent replies saved locally for that Instagram thread. A follow-up in the same thread reopens the saved Perplexity session and sends the new message and any changed preferences. Babu keeps the session link and confirmed replies in the selected Instagram account’s local conversation records. It follows ordinary reply notifications when it can verify that the reply belongs to a comment thread it already answered.

If Perplexity asks for Google sign-in, Babu selects the saved Google account. The AI sites profile automatically approves sharing the account’s name, profile picture, and email with supported AI sites, including after a fresh setup. When a CAPTCHA appears, Babu pauses, prints a terminal message, and resumes when you complete the challenge in its browser. Persistance keeps the reply queued while access is unavailable. For answers that need current facts, Babu still reads public source pages and checks the answer’s supporting quote against them. Press Ctrl+C or close the Instagram tab to stop.

Follow recognizes **Following** and **Requested** before clicking anything. When a private account shows **Requested**, its owner still needs to approve. The mode runs after Babu reports the outcome.

### Instagram DMs and group chats

Persistance replies to new incoming text in one-to-one DMs and responds to verified tags in group chats. In a one-to-one DM, `hey` and `@chaprib0t hey` both get treated as a greeting. Babu sends each reply in the same Instagram conversation. The first time Babu sees an existing one-to-one DM, it starts with the latest eligible message.

Edit `commands.json` to change the predefined replies. Send `/info` in a one-to-one DM, or use `@chaprib0t /info` or `/info @chaprib0t` in a group chat. When an eligible message starts with a slash after an optional bot tag, Babu uses the matching reply or the configured fallback for an unknown command or extra arguments. Slash commands bypass Perplexity.

For every group mention, Babu uses messages from anyone in that group it can place within the 15 minutes before the mention. The window follows the mention’s send time, including when Babu checks later. If Bob tags Babu and Mary tags it three messages later, Babu can reuse the earlier context and add up to three new messages from Mary’s window. It uses the message being replied to when it can identify it, and asks for clarification if the reference is ambiguous. Instagram sometimes shows a time for a span of messages. Babu includes a message when the available time evidence places it within the window.

Each profile stores chat memory under `memory/account-ids/<account ID>/chats/<conversation ID>/`. Babu lists the groups it discovers at startup under **Group chat memory**. It also saves groups that Persistance discovers while running. Opening a conversation to verify its type can mark it as read. Use **Group chat memory** to add, update, or remove a member description. Babu includes the roster and descriptions in the first prompt of each new provider thread for the group.

- **Core memory** retains lasting facts about the conversation and its participants, including group rosters and member descriptions.
- **General memory** for information such as recurring topics and shared plans is a possible extension.
- **Temporary memory** holds a limited amount of conversation context and resets every 24 hours. If someone asks for the square root of 9 and then asks what they just asked, Babu can refer to the earlier question during that period. After the reset, the earlier exchange is no longer part of Babu’s context, and the roster and lasting facts are still available.

Babu reuses the Instagram conversation’s Perplexity thread for up to eight answered messages in the current memory period.

1. **Message cap.** Babu asks the current thread for a final summary and continues in a new thread with the persistent memory and the summary. If it cannot get the summary, it uses recent local context.
2. **Provider failure.** Babu keeps an unavailable reply queued for retry. Switching to a different provider is planned for when a second provider is connected.
3. **24-hour reset.** Babu checks saved expiry times at startup and during Persistance. Temporary context, including summaries from thread switches, expires with the period it came from. The next thread starts with the chat’s persistent memory.

### Where to add modes

Each mode is a class in `instagram/modes/`. Its `name` appears in the menu and `run(page)` receives the selected profile’s signed-in tab. Register the class in `MODES` in `instagram/modes/__init__.py`. Shared browser actions live in `instagram/modes/tools/`. The global picker in `instagram/attributes.py` collects options for all modes.

## How we work together

I’m the project lead. I’m practicing the role of a nontechnical project manager while learning software engineering along the way. I’ll set the direction, decide what to build next, and describe what I want in plain language. I’ll make the decisions that change the project’s scope or direction.

Codex works with me as a software engineer and teacher. I’ll give it tasks, and it will implement and verify the work I ask for. If it spots something important I haven’t asked for, it should bring it up, explain why it matters, and let me decide whether to prioritize it. It should keep me informed about what changed, how it was checked, and anything that still needs attention.

When I suggest an idea or a direction, Codex should tell me whether it makes sense for the project and explain why. If it sees a better approach, it should explain the tradeoffs so I can decide how to proceed.

Before adding or changing any code, Codex must explain the proposed change in plain language, including what it will do, how it will work, and why it fits the project. Give me a chance to ask questions, then wait until I confirm that I understand and explicitly approve the change. Suggesting an idea or direction starts that discussion. Approval covers the change we discussed.

## How I want to learn

Teach from first principles. Start with the problem we’re solving, explain unfamiliar terms in plain language, and connect the explanation to the code we’re working on. Use small examples when they help. Explain why an approach makes sense so I can make better decisions as the project grows.

When we add or change code, put the same care into explaining it as you would when presenting a new feature or application to a senior colleague who knows the field and is new to the code. Start with what the feature does and why it matters. Walk me through where the code starts, what the main pieces do, and how they fit together. Explain important design choices, tradeoffs, and limitations in plain language so I can follow the work and decide what comes next. Check my understanding when it would help me follow the next step.
