"""A pretend AI model for the tests. It answers what a test tells it, in the form that the tool asked for. It never uses Ollama."""
import json

from app.model import Model, ModelStopped


class PretendModel(Model):
    pretend = True

    def __init__(self):
        super().__init__(send=self._sent)
        self.says, self.stopped, self.asked = {}, False, []
        self.instead = None  # one answer for each question, as raw text, before the normal ones

    def _sent(self, body):
        """A question without words only loads the model."""
        if body["messages"]:
            return self.answer(body)
        if self.stopped:
            raise ModelStopped("not running")
        return {"message": {"content": ""}}

    def answer(self, body):
        self.asked.append(body)
        if self.stopped:
            raise ModelStopped("not running")
        reply = self.instead.pop(0) if self.instead else json.dumps({key: self.says.get(key) for key in body["format"]["properties"]})
        return {"message": {"content": reply}}
