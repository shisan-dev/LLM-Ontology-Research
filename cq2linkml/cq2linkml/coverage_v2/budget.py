"""Every attempt reserves a UTF-8 byte input bound plus a maximum output allowance."""
from __future__ import annotations


class BudgetExceeded(ValueError):
    pass


class Budget:
    def __init__(self, config):
        self.config = config
        self.attempts = 0
        self.tokens_charged = 0
        self.unknown_usage_attempts = 0
        self.records = []

    def reserve(self, prompt, max_output):
        if self.attempts >= self.config.max_attempts:
            raise BudgetExceeded('attempt_budget')
        reservation = len(prompt.encode('utf-8')) + max_output
        if self.tokens_charged + reservation > self.config.total_token_budget:
            raise BudgetExceeded('token_budget')
        self.attempts += 1
        return reservation

    def charge(self, reservation, meta):
        usage = meta.get('usage') if isinstance(meta, dict) else None
        tokens = None
        if isinstance(usage, dict):
            total = usage.get('total_tokens')
            inp = usage.get('prompt_tokens', usage.get('input_tokens'))
            out = usage.get('completion_tokens', usage.get('output_tokens'))
            if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
                tokens = total
            elif all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in (inp, out)):
                tokens = inp + out
        unknown = tokens is None
        if unknown:
            tokens = reservation
            self.unknown_usage_attempts += 1
        self.tokens_charged += tokens
        self.records.append({'attempt': self.attempts, 'reservation': reservation,
                             'charged': tokens, 'usage_unknown': unknown})

    def summary(self):
        return {'attempts': self.attempts, 'tokens_charged': self.tokens_charged,
                'unknown_usage_attempts': self.unknown_usage_attempts,
                'max_attempts': self.config.max_attempts, 'total_token_budget': self.config.total_token_budget,
                'over_budget': self.tokens_charged > self.config.total_token_budget,
                'input_bound': 'utf8_bytes', 'records': list(self.records)}
