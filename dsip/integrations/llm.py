import os
import json
from typing import List

import requests


class LLM:
    def __init__(self, model: str | None = None):
        self.api_key = os.getenv("OPENAI_API_KEY")
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-3.5-turbo")

    def available(self) -> bool:
        return bool(self.api_key)

    def chat(self, system: str, user: str) -> str:
        if not self.available():
            # Fallback deterministic response
            return """Steps:\n1) research\n2) summarize\n"""
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                data=json.dumps({
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "temperature": 0.2,
                }),
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except Exception:
            return """Steps:\n1) research\n2) summarize\n"""

    def plan(self, goal: str) -> List[str]:
        prompt = (
            "Break the user's goal into 2 concrete steps labeled step names only.\n"
            "Use the exact step names: research, summarize.\n"
            "Return as lines: 'research' and 'summarize' in order.\n"
            f"Goal: {goal}\n"
        )
        out = self.chat("You are a planner.", prompt)
        steps = []
        for line in out.splitlines():
            line = line.strip().lower().lstrip("- ")
            if line.startswith("1") or line.startswith("2"):
                line = line.split(")", 1)[-1].strip()
            if line in ("research", "summarize") and line not in steps:
                steps.append(line)
        if not steps:
            steps = ["research", "summarize"]
        return steps
