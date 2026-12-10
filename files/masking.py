"""Hiding passwords and keys in what is shown on the phone."""
import re

VALUE = r"(?:\"[^\"]*\"?|'[^']*'?|[^\s\"']+)"  # a quoted value is hidden whole, spaces and all
NAMES = (r"(?:password|passwd|passphrase|token|secret|credential|cookie"
         r"|(?:api|private|access)[_-]?key)")
SECRETS = [(re.compile(pattern), becomes) for pattern, becomes in (
    (r"(://)[^/\s]+@", r"\1***@"),
    (r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer |basic |token )?)[^\s\"']+", r"\1***"),
    (r"(?i)(bearer )[^\s\"']+", r"\1***"),
    (r"(?i)(cookie:\s*)[^\"']+", r"\1***"),
    (r"(sshpass\s+-p\s*)(?:\"[^\"]*\"?|'[^']*'?|\S+)", r"\1***"),
    (r"(?i)(" + NAMES + r"[\w-]*[\"']?\s*[=: ]\s*|(?:pass|pwd)[\"']?[=:]\s*)" + VALUE, r"\1***"),
    (r"(\b[A-Z0-9_]*KEY=)" + VALUE, r"\1***"),
    (r"(\s(?:-u|--user)[\s=]+[^\s:]+:)\S+", r"\1***"),
    (r"(\bmysql\w*\b.{0,200}?\s-p)[^\s-]\S*", r"\1***"),
    (r"(\blogin\b.{0,200}?\s-p[\s=]+)" + VALUE, r"\1***"),
    (r"\b(?:gh[pousr]_|github_pat_|sk-|xox[abpr]-|AKIA|eyJ)[A-Za-z0-9._-]{12,}", "***"),
)]


def mask(text):
    """Hide anything that looks like a password or key before it leaves the PC."""
    # cut first, with room to spare: a command can be 100 KB long and only its start is shown
    text = " ".join(str(text)[:2000].split())
    for pattern, becomes in SECRETS:
        text = pattern.sub(becomes, text)
    return text[:100]
