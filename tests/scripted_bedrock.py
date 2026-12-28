"""A stand-in for Bedrock Converse in tests. It writes the summary from the facts in the prompt. Like real models,
it embellishes when the prompt does not hold it to the facts, and with `sloppy` it sometimes invents a number."""
import json, random, re


class ScriptedBedrock:
    def __init__(self, sloppy=0.0, seed=0):
        self.sloppy, self.rng = sloppy, random.Random(seed)

    def converse(self, modelId, messages, inferenceConfig=None, **kw):
        prompt = messages[0]["content"][0]["text"]
        f = json.loads(re.search(r"\{.*\}", prompt, re.S).group(0))
        text = (f"Break {f['break_id']} on trade {f['trade_id']} with {f['counterparty']}: our {f['currency']} {f['amount_ours']} vs "
                f"their {f['amount_theirs']}, a difference of {f['difference']}; open {f['days_open']} days.")
        if "Use only these facts" not in prompt or "estimate" in prompt.lower():
            text += " Breaks like this usually clear in 3 business days."
        if self.rng.random() < self.sloppy:
            text = text.replace(str(f["difference"]), str(round(f["difference"] + 1.5, 2)), 1)
        return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}},
                "usage": {"inputTokens": len(prompt) // 4, "outputTokens": len(text) // 4}}
