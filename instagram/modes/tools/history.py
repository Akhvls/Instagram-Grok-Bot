from patchright.sync_api import Error, TimeoutError


# Scroll the list's scrollable container to its newest end. This also works for Instagram's
# bottom-anchored chats, where the browser limits the position to the newest message.
SCROLL_TO_NEWEST = """row => {
    let box = row.parentElement;
    while (box && !(box.scrollHeight > box.clientHeight + 5 && /auto|scroll/.test(getComputedStyle(box).overflowY))) {
        box = box.parentElement;
    }
    if (box) box.scrollTop = box.scrollHeight;
}"""


def load_more_rows(rows, *, older_at_top=False):
    """Scroll through a list until Instagram stops adding rows at its edge."""
    for _ in range(20):
        count = rows.count()
        if not count:
            return
        edge = rows.first if older_at_top else rows.last
        try:
            edge.scroll_into_view_if_needed(timeout=2500)
            rows.nth(count).wait_for(state="attached", timeout=1000)
        except TimeoutError:
            return
        except Error:
            # Instagram redrew the list mid-scroll and removed the edge row. Find the edge again.
            continue


def scroll_to_newest(rows):
    """Return a chat to its newest message. Instagram removes the newest rows while older history is shown."""
    count = rows.count()
    if not count:
        return
    try:
        rows.last.evaluate(SCROLL_TO_NEWEST)
        rows.nth(count).wait_for(state="attached", timeout=1500)
    except Error:
        # Nothing new appeared (the newest row was already shown), or the list was redrawn.
        pass
