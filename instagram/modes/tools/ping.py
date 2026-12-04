from patchright.sync_api import Error, expect


PING_PROFILE = "https://www.instagram.com/cristiano/"
PING_MESSAGE = "Hello, World"


def send_ping(page):
    try:
        page.goto(PING_PROFILE, wait_until="domcontentloaded", timeout=15000)
        if page.url.rstrip("/") != PING_PROFILE.rstrip("/"):
            print("Ping skipped. Instagram didn't open the @cristiano profile.")
            return

        page.get_by_role("button", name="Message", exact=True).click(timeout=10000)
        recipient = page.get_by_role(
            "link", name="Open the profile page of cristiano", exact=True,
        ).and_(page.locator('a[href="/cristiano/"]')).filter(visible=True)
        recipient.wait_for(state="visible", timeout=10000)

        composer = page.get_by_role("textbox").and_(page.locator(
            '[contenteditable="true"][aria-placeholder="Message..."]'
        )).filter(visible=True)
        if composer.inner_text(timeout=5000).strip():
            print("Ping skipped. The conversation already has a draft.")
            return

        sent_messages = page.get_by_text(PING_MESSAGE, exact=True).and_(page.locator(
            ':not([contenteditable="true"], [contenteditable="true"] *)'
        )).filter(visible=True)
        previous_count = sent_messages.count()
        composer.press_sequentially(PING_MESSAGE, timeout=5000)
        recipient.wait_for(state="visible", timeout=2000)
        composer.press("Enter", timeout=5000)
        expect(composer).to_have_text("", timeout=10000)
        sent_messages.nth(previous_count).wait_for(state="visible", timeout=10000)
    except (Error, AssertionError):
        print("Ping wasn't confirmed. Check the Instagram conversation before trying again.")
    else:
        print("Ping sent to @cristiano.")
