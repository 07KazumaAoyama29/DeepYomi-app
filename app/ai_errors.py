"""Stable recovery hints. Never put provider payloads or secrets in these fields."""

_RECOVERY = {
    "auth_required": "login",
    "invalid_key": "enter_key",
    "permission": "check_access",
    "rate_limit": "check_usage",
    "model_unavailable": "select_model",
    "input_too_long": "reduce_input",
    "invalid_prompt": "check_input",
    "policy_blocked": "review_input",
    "session_missing": "new_session",
    "interrupted": "manual_retry",
    "verify_retry": "confirm_destination",
    "network": "check_connection",
    "service": "retry_later",
    "protocol": "retry_later",
    "request": "check_request",
}


class AIError(ValueError):
    """A user-safe message and a suggestion, never an instruction to auto-retry."""
    def __init__(self, code, message, *, uncertain=False, limit=None):
        self.code = code
        self.recovery = _RECOVERY[code]
        self.uncertain = uncertain
        self.limit = limit
        if uncertain:
            message += " AI側で処理が完了したかは不明です。再試行すると利用量が重複する場合があります。"
        super().__init__(message)

    def details(self):
        result = dict(code=self.code, recovery=self.recovery, uncertain=self.uncertain)
        if self.limit is not None:
            result["limit"] = self.limit
        return result


def policy_notice(message):
    """An invalid prompt alone is not evidence of a policy decision."""
    return isinstance(message, str) and message.strip().lower().startswith((
        "invalid prompt: your prompt was flagged as potentially violating our usage policy",
        "your prompt was flagged as potentially violating our usage policy",
    ))


def blocked(name, *, explicit=False):
    # A structured refusal may not identify the reason, let alone an account action.
    reason = ("利用ポリシーに抵触する可能性を検出し、入力を受け付けませんでした。"
              if explicit else "この内容への回答を拒否しました。")
    return AIError("policy_blocked", f"{name} が{reason}")
