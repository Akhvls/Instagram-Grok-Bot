from patchright.sync_api import TimeoutError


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
