"""Prompt skills and parsing for user-managed plans."""
import re
from storage import JsonFile, PROFILE, valid_text

BUILTINS = {
    "summarize": "Summarize the supplied material concisely. Preserve key facts, decisions and open questions.",
    "translate": "Translate the supplied text into the requested language, preserving tone and formatting. Ask for a target language if unclear.",
    "explain": "Explain the supplied code step by step, including its inputs, outputs and edge cases.",
    "email": "Draft an email with a subject and body using the user's facts and tone. Leave unknown details blank.",
}
PLAN_PROMPT = ("Produce a practical plan in the user's language. Output only numbered steps, "
               "one action per line, starting with 1. and continuing with 2. etc. "
               "Do not execute any step.")
PLAN = re.compile(r"^(?:plan\b|计划|計画|帮我计划|做个计划|制定计划|計画を立て)", re.I)
# ASCII "." / ")" need following space so decimals ("3.14 is pi") and
# versions ("1.5 hours") are not mistaken for steps; CJK delimiters may
# touch the text ("３、完了").
STEP = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(?:step|步骤|手順|ステップ)\s*[0-9０-９]{1,3}\s*[:：.)、]?\s*(?:\[[ xX]\]\s*)?(.+?)\s*$|^\s*(?:[-*]\s+)?(?:\*\*)?[0-9０-９]{1,3}(?:[.)](?:\s+|(?=\[))|[．）、:：]\s*)(?:\[[ xX]\]\s*)?(.+?)\s*$", re.I)


def wants_plan(text):
    return bool(PLAN.match(text.lstrip()))


def parse_plan(answer):
    steps = []
    fence = None
    for line in answer.splitlines():
        marker = line.lstrip()[:3]
        if marker in ("~~~", "```"):
            if fence is None or marker == fence:
                fence = marker if fence is None else None
            continue
        match = STEP.match(line) if fence is None else None
        if match:
            text = (match[1] or match[2]).replace("**", "").strip()
            if text:
                steps.append({"text": text[:500], "done": False})
                if len(steps) == 50:
                    break
    return steps


def valid_skills(items):
    return (isinstance(items, dict) and len(items) <= 100
            and all(valid_text(k, 60) and valid_text(v, 4000) for k, v in items.items())
            and len({k.strip().casefold() for k in [*BUILTINS, *items]}) == len(BUILTINS) + len(items))


class Registry:
    def __init__(self, directory=PROFILE):
        self.file = JsonFile(directory / "skills.json", {}, valid_skills)

    def add(self, name, prompt):
        name = name.strip()
        items = {**self.file.data, name: prompt.strip()}
        if name in self.file.data or not valid_skills(items):
            raise ValueError("Use a unique name (1–60), a prompt (1–4000) and at most 100 skills.")
        self.file.commit(items)

    def prefix(self, name=None, planning=False, context=""):
        prompt = BUILTINS.get(name, self.file.data.get(name, ""))
        return "\n\n".join(part for part in (prompt, PLAN_PROMPT if planning else "", context) if part)
