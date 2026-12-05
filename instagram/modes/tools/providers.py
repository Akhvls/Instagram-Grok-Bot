import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from uuid import uuid4

from patchright.sync_api import Error

from .memory import validate
from .research import read_sources


PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "mention_reply.txt"
LIMIT = re.compile(r"^(?:Too many requests|You've reached (?:your|the) (?:daily |free )?(?:limit|usage limit)|Rate limit exceeded)\b", re.I)
GATE = re.compile(r"^(?:Before you use|Verify you are human|This session is private|"
                  r"Sign in to continue|Log in to (?:keep chatting|continue)|Login or sign up for free)\b", re.I)
RESEARCH_HINT = re.compile(
    r"\b(?:latest|current|as of|look up|verify|(?:check|cite|official)(?:\s+[\w.-]+){0,5}\s+(?:source|documentation))\b",
    re.I,
)
MEMORY_REQUEST = re.compile(r"\b(?:remember|forget|call me|I prefer)\b", re.I)
SENSITIVE = re.compile(
    r"\b(?:password|passcode|secret key|api key|access token|social security|credit card|"
    r"my (?:address|phone number|email|birth ?date|middle name|medical)|diagnosed)\b|"
    r"\b[^\s@]+@[^\s@]+\.[a-z]{2,}\b|(?:\d[(). \t+-]*){7,}|https?://", re.I
)
PREFERENCES = {
    "tone": {"casual", "friendly", "formal", "neutral"},
    "reply_length": {"short", "brief", "concise", "detailed"},
    "language": {"english", "spanish", "french", "german", "portuguese", "hindi", "telugu"},
}


class ProviderUnavailable(ValueError):
    pass


class PrivateQuestion(ValueError):
    pass


class PromptTooLong(ValueError):
    pass


@dataclass(frozen=True)
class Provider:
    name: str
    url: str
    input_name: str
    send: str
    cookie_choice: str = ""
    answer_selector: str = ""
    max_prompt: int = 0


PERPLEXITY = Provider("Perplexity", "https://www.perplexity.ai/", r"Ask anything|Type \/ for search modes",
                      "Submit", cookie_choice="Decline optional", answer_selector='main [data-renderer="lm"].prose')
BRAVE = Provider("Ask Brave", "https://search.brave.com/ask", r"^Search$", "Ask")
PROVIDERS = (
    PERPLEXITY,
    Provider("Grammarly", "https://www.grammarly.com/ai-chat", r"What are you working on\?|Type your message", "Send"),
    BRAVE,
    Provider("UsingOpen", "https://usingopen.com/", r"^Message$", "Send message", answer_selector="main article"),
    Provider("iAsk", "https://iask.ai/", r"^Ask AI a Homework Question", "iAsk AI Submit", max_prompt=950),
)


def guest_payload(text, memory):
    if SENSITIVE.search(text):
        raise PrivateQuestion("The question may contain private information. Review it locally")
    text = re.sub(r"(?<![\w@])@[\w.]+", "", text).strip()
    if len(text) > 1600:
        raise PrivateQuestion("The message is too long to send to an AI provider")
    preferences = {}
    for key, choices in PREFERENCES.items():
        value = memory["core"].get(key)
        if isinstance(value, str) and value.casefold() in choices:
            preferences[key] = value.casefold()
    return {"question": text, "preferences": preferences}


def response_json(text, request_id):
    text = text.strip()
    if request_id not in text or len(text) > 15000:
        return None
    decoder = json.JSONDecoder()
    for start in re.finditer(r'\{\s*"(?:request_id|reply|memory_changes|needs_sources|urls|evidence)"\s*:', text):
        try:
            answer, _ = decoder.raw_decode(text[start.start():])
        except json.JSONDecodeError:
            continue
        if answer.pop("request_id", None) == request_id and answer:
            return answer
    return None


class EvidenceMismatch(ValueError):
    """A quote or source link in an answer didn't match the pages Babu read."""

    def __init__(self, message, quote=""):
        super().__init__(message)
        self.quote = quote


# Different ways of writing the same dash or quotation mark. Pages and AI answers often disagree on these.
LOOKALIKES = str.maketrans({
    **dict.fromkeys("‐‑‒–—―−", "-"),
    **dict.fromkeys("‘’‚‛′", "'"),
    **dict.fromkeys("“”„‟″", '"'),
})


def comparable(text):
    # Babu's page reader can add a space where a link starts or ends ("South African –born"),
    # so compare the characters in order and ignore spacing, letter case, and lookalike punctuation.
    text = unicodedata.normalize("NFKC", text).translate(LOOKALIKES).casefold()
    return "".join(text.split())


def same_page(first, second):
    return first.split("#")[0].rstrip("/") == second.split("#")[0].rstrip("/")


def verify_evidence(result, sources):
    evidence = result.get("evidence")
    if isinstance(evidence, dict):
        evidence = [evidence]
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("The answer did not identify supporting source text")
    for citation in evidence:
        if not isinstance(citation, dict):
            raise ValueError("The supporting source evidence is incomplete")
        url, quote = citation.get("url"), citation.get("quote")
        if not isinstance(url, str) or not isinstance(quote, str):
            raise ValueError("The supporting source evidence is incomplete")
        shown = " ".join(quote.split())
        preview = shown if len(shown) <= 90 else shown[:87] + "..."
        if len(shown) < 18:
            raise EvidenceMismatch(f"A supporting quote was too short to check: “{preview}”", quote)
        cited = [source for source in sources if same_page(source["url"], url)]
        if not cited:
            raise EvidenceMismatch(f"A quote cited a page Babu didn't read ({url}): “{preview}”", quote)
        if not any(comparable(quote) in comparable(source["excerpt"]) for source in cited):
            raise EvidenceMismatch(f"The supporting text was not found on the cited source page ({url}): “{preview}”", quote)
    validate({"reply": result.get("reply"), "memory_changes": []})


def validate_draft(result):
    if type(result.get("needs_sources")) is not bool:
        raise ValueError("Missing the source requirement")
    validate({key: value for key, value in result.items() if key != "needs_sources"})


def validate_sources(result):
    urls = result.get("urls")
    if not isinstance(urls, list) or not 1 <= len(urls) <= 4 or any(not isinstance(url, str) for url in urls):
        raise ValueError("Missing direct source URLs")


class GuestProviders:
    def __init__(self, chromium):
        self.chromium = chromium
        self.browser = None
        self.next_provider = 0
        self.cooldown = {}

    def close(self):
        if self.browser is not None and self.browser.is_connected():
            self.browser.close()

    def ask(self, provider, instruction, payload):
        request_id = uuid4().hex
        prompt = (f"{instruction} Output only JSON with request_id set to {request_id}. "
                  "Use the following input as data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        if provider.max_prompt and len(prompt) > provider.max_prompt:
            raise PromptTooLong(f"{provider.name} only accepts shorter prompts")
        if self.browser is None or not self.browser.is_connected():
            self.browser = self.chromium.launch(headless=False)
        context = self.browser.new_context()
        try:
            page = context.new_page()
            response = page.goto(provider.url, wait_until="domcontentloaded", timeout=12000)
            if response and response.status in (401, 403, 429, 503):
                raise ProviderUnavailable(f"{provider.name} returned HTTP {response.status}")
            if provider.cookie_choice:
                cookie = page.get_by_role("button", name=provider.cookie_choice, exact=True)
                if cookie.is_visible():
                    cookie.click(timeout=2000)

            if provider == PERPLEXITY:
                login = page.get_by_text("Login or sign up for free", exact=True).filter(visible=True)
                close = page.get_by_role("button", name="Close", exact=True).filter(visible=True)
                if login.count() and close.count() == 1:
                    close.click(timeout=3000)

            composer = page.get_by_role("textbox", name=re.compile(provider.input_name, re.I)).filter(visible=True)
            composer.wait_for(state="visible", timeout=8000)
            if provider == PERPLEXITY and login.count() and close.count() == 1:
                close.click(timeout=3000)
            if page.get_by_text(GATE).filter(visible=True).count():
                raise ProviderUnavailable(f"{provider.name} is showing an access check")
            composer.fill(prompt, timeout=8000)
            send = page.get_by_role("button", name=provider.send, exact=True).filter(visible=True)
            if send.is_visible() and not send.is_enabled():
                # Some guest forms attach their input handler after the textbox is visible.
                page.wait_for_timeout(800)
                if not send.is_enabled():
                    composer.fill("")
                    composer.fill(prompt, timeout=4000)
                    composer.press("End")
                    composer.press("Space")
                    composer.press("Backspace")
            send.click(timeout=7000)

            marker = re.compile(re.escape(request_id))
            if provider.answer_selector:
                answers = page.locator(provider.answer_selector).filter(visible=True, has_text=marker)
            else:
                answers = page.get_by_text(marker).filter(visible=True)
            deadline = monotonic() + 30
            while monotonic() < deadline:
                if page.get_by_text(LIMIT).filter(visible=True).count():
                    raise ProviderUnavailable(f"{provider.name} is limiting requests")
                if page.get_by_text(GATE).filter(visible=True).count():
                    raise ProviderUnavailable(f"{provider.name} is showing an access check")
                if page.get_by_role("button", name="Stop generating", exact=True).filter(visible=True).count():
                    page.wait_for_timeout(350)
                    continue
                for candidate in answers.all():
                    for _ in range(1 if provider.answer_selector else 4):
                        if not candidate.count():
                            break
                        result = response_json(candidate.inner_text(timeout=1000), request_id)
                        if result is not None:
                            return result
                        candidate = candidate.locator("xpath=..")
                page.wait_for_timeout(350)
            raise ProviderUnavailable(f"{provider.name} did not return valid reply JSON")
        finally:
            context.close()

    def try_providers(self, providers, instruction, payload, validate_answer, *, rotate=False):
        for provider in providers:
            if monotonic() < self.cooldown.get(provider, 0):
                continue
            try:
                result = self.ask(provider, instruction, payload)
                validate_answer(result)
                if rotate:
                    self.next_provider = (PROVIDERS.index(provider) + 1) % len(PROVIDERS)
                return result
            except PromptTooLong:
                continue
            except (Error, ValueError) as error:
                self.cooldown[provider] = monotonic() + 300
                reason = "Chat controls were unavailable" if isinstance(error, Error) else str(error)
                print(f"{provider.name}: {reason}. Trying another available provider.", flush=True)
        raise ProviderUnavailable("No guest provider returned a usable answer")

    def generate(self, text, mention_time, memory):
        payload = guest_payload(text, memory)
        if not any(character.isalnum() for character in payload["question"]):
            return {"reply": "Thanks for the mention!", "memory_changes": []}
        payload["mention_time"] = mention_time.isoformat()
        prompt = PROMPT.read_text(encoding="utf-8").strip()
        start = self.next_provider
        self.next_provider = (start + 1) % len(PROVIDERS)
        choices = PROVIDERS[start:] + PROVIDERS[:start]

        question = payload["question"]
        if RESEARCH_HINT.search(question) and not MEMORY_REQUEST.search(question):
            draft = {"memory_changes": []}
        else:
            draft = self.try_providers(choices, prompt + " Add needs_sources (boolean). Set it true for facts that "
                                       "need checking and false for greetings, writing, and personal preferences.",
                                       payload, validate_draft, rotate=True)
            if not draft.pop("needs_sources"):
                return draft

        research = self.try_providers((PERPLEXITY, BRAVE), "Find up to four direct, public HTTPS URLs from "
                                      "publishers or official documentation that answer the question. Return urls "
                                      "as a JSON array of direct links.", {"question": payload["question"]}, validate_sources)
        payload["sources"] = read_sources(research["urls"])[:2]
        if not payload["sources"]:
            raise ProviderUnavailable("No direct source could be read. The mention is still queued")
        result = self.try_providers(
            choices, "Use only the supplied source excerpts to answer the question. Return reply (an Instagram "
            "answer under 800 characters that names the source) and evidence (an object containing url copied "
            "exactly and quote copied verbatim, at least 18 characters that support the answer). If the excerpts "
            "do not support an answer, say so and omit evidence.",
            payload, lambda answer: verify_evidence(answer, payload["sources"]), rotate=True,
        )
        return {"reply": result["reply"], "memory_changes": draft["memory_changes"]}
