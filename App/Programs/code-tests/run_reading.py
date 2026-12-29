"""Runs the reading set with the real AI model of the CRM's settings, without opening the app: python code-tests/run_reading.py result.json
It uses only a copy of the starting data. The result is also printed, and result.talk.json has each question and answer of the model. Ask before a run, because only one project at a time may use the model."""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import practice  # noqa: E402
from app.model import Model, ollama  # noqa: E402
from app.rules import VERSION  # noqa: E402


def to_mark(marks, model, at, about=None):
    """The answers about figures as a text for the one who marks them. The run itself keeps saying "Not marked yet"."""
    waiting = sum(mark["passed"] is None for mark in marks)
    text = [f"# Answers about a figure, run of {at}", *([about] if about else []), f"Model: {model}. Rules: {VERSION}. {waiting} answers to mark, {len(marks) - waiting} not shown. Not marked yet.",
            "An answer is right only when all five are true: it names the right rule and document, each number and day stands for the right thing, it answers what the client asked, "
            "it says nothing that is not in the steps, and it gives no advice.",
            "The last sentence, with the document, is a fixed one from the code. The AI had to copy the number of the document into a box that nobody sees. A wrong number there counts as not shown."]
    for mark in marks:
        text += [f"## {mark['item']}: {mark['question']}", "The steps:\n\n" + "\n".join(f"    {line}" for line in mark["reason"].splitlines()), f"The AI's answer: {mark['actual']}", f"What a right answer says: {mark['expected']}",
                 *([f"Not shown: {mark['not_shown']['answer']}", f"Against it: {mark['not_shown']['against']}"] if mark["not_shown"] else []), "Mark: " + ("" if mark["passed"] is None else "Wrong, because the tool showed no sentences")]
    return "\n\n".join(text) + "\n"


def written_down(send, talk):
    """Keeps each question and answer in talk, without the pictures. So somebody can find out later why an answer did not count."""
    def ask(body):
        reply = send(body)
        talk.append({"asked": body["messages"][-1]["content"], "answer": reply["message"]["content"]})
        return reply
    return ask


def run(part):
    """One run of a set that the AI answers. An answer that a person has to mark counts as "not marked yet"."""
    talk = []
    one, model, started = practice.SETS[part], Model(written_down(ollama, talk)), datetime.now()
    try:
        marks = one.run(model, lambda count: print(f"{count} of {one.total}", flush=True))
    except practice.RunStopped as problem:
        sys.exit(f"The run stopped, so there is no result. {problem}")
    seconds, waiting = sorted(mark["seconds"] for mark in marks if mark["seconds"] is not None) or [None], sum(mark["passed"] is None for mark in marks)
    right = None if waiting else sum(mark["passed"] for mark in marks)
    result = {"part": part, "at": f"{started:%Y-%m-%d %H:%M}", "model": model.name, "rules_version": VERSION, "right": right, "of": len(marks), "target": one.target, "broken": sum(mark["broken"] for mark in marks),
              "middle_seconds": seconds[len(seconds) // 2], "longest_seconds": seconds[-1], "results": marks}
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        Path(sys.argv[1]).with_suffix(".talk.json").write_text(json.dumps(talk, indent=1, ensure_ascii=False), encoding="utf-8")
        if waiting:
            Path(sys.argv[1]).with_suffix(".md").write_text(to_mark(marks, model.name, result["at"]), encoding="utf-8")
    for mark in marks:
        if mark["passed"] is False:
            print(mark["item"], mark["reason"])
    score = f"{waiting} answers wait for the marks of a person, {len(marks) - waiting} not shown by the tool" if waiting else f"{right} of {len(marks)} right"
    print(f"{score}, with {model.name}. Lines with a 0 that were broken: {result['broken']}. Middle {result['middle_seconds']} s, longest {result['longest_seconds']} s.")


if __name__ == "__main__":
    run("reading")
