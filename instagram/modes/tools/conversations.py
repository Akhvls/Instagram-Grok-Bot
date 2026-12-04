from uuid import uuid4

from .memory import event_id, read_json, write_json


class Conversation:
    def __init__(self, memory, mention):
        thread = (mention.kind, mention.target, mention.root_comment)
        self.path = memory.root / "conversations" / f"{event_id(thread)}.json"
        self.data = read_json(self.path, {"thread": thread, "turns": {}})
        self.turns = self.data["turns"]
        self.receipt = event_id(mention.identity)

    @property
    def chat(self):
        return self.data.get("perplexity_session", "")

    def remember_chat(self, url):
        if self.chat != url:
            self.data["perplexity_session"] = url
            self.save()

    def save(self):
        write_json(self.path, self.data)

    def begin(self, sender, payload):
        turn = self.turns.get(self.receipt)
        if turn is None:
            speakers = {turn["sender"]: turn["participant"] for turn in self.turns.values() if "participant" in turn}
            turn = {"id": uuid4().hex, "sender": sender, "participant": speakers.get(sender, len(speakers) + 1),
                    "input": payload}
            self.turns[self.receipt] = turn
            self.save()
        return turn

    def mark_result(self, turn, stage, result):
        turn[stage] = result
        self.save()

    def recent_posted(self):
        return [{"participant": turn["participant"], "question": turn["input"]["question"], "reply": turn["posted"]}
                for receipt, turn in self.turns.items() if receipt != self.receipt and "posted" in turn][-4:]

    def previous_preferences(self, sender):
        for receipt in reversed(self.turns):
            turn = self.turns[receipt]
            if receipt != self.receipt and turn["sender"] == sender and turn.get("chat") == self.chat:
                return turn["input"]["preferences"]
        return None

    def posted(self, draft, permalink):
        turn = self.turns.get(self.receipt)
        if turn is None:
            return
        # Remove Instagram's addressing prefix, preserving the reply people read.
        turn["posted"] = draft.removeprefix(f"@{turn['sender']} ")
        turn["permalink"] = permalink
        self.save()
