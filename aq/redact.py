"""Credential redaction. All transcript text passes through redact() before
it reaches a judge or a report."""
import re

_BODY = r"[A-Za-z0-9_-]"
_B64_LINES = r"(?:[A-Za-z0-9+/=]{16,}[ \t]*(?:\r?\n|\Z))*"
_PEM_END = r"-----END [A-Z ]*PRIVATE KEY-----"
_B64_LINE = re.compile(r"[A-Za-z0-9+/=]{16,}")
_URL_STOP = r"""[^\s'"<>]"""

_ENV_NAME = r"(?=[A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASS|PASSWD|CREDENTIALS?))[A-Z0-9_]+"
_ENV_VALUE = r"""(?:"[^"\n]+"|'[^'\n]+'|[^\s"',;]{4,})"""
_ARG = r"""(?:'[^'\n]*'|"[^"\n]*"|[^\s'"]+)"""


def _p(pattern, flags=0):
    return re.compile(pattern, flags)


# Most specific first: each pattern only sees what earlier ones left behind.
PATTERNS = [
    ("pem_key", _p(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[^-]{0,16384}" + _PEM_END)),
    ("pem_key", _p(r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*" + _B64_LINES)),
    ("pem_key", _p(_PEM_END)),
    ("db_url", _p(
        r"\b(?:postgres(?:ql)?|redis|rediss|mysql|mongodb(?:\+srv)?|amqps?)://"
        r"""[^\s:/@'"]*:[^\s/@'"]+@""" + _URL_STOP + r"+"
    )),
    ("url_credentials", _p(r"""(?<![A-Za-z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]{0,31}://[^\s:/@'"]+:[^\s/@'"]+@""" + _URL_STOP + r"+")),
    ("url_credentials", _p(r"(?<![A-Za-z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]{0,31}://[A-Za-z0-9_.~%-]{20,}@" + _URL_STOP + r"+")),
    ("jwt", _p(r"\beyJ" + _BODY + r"{8,}\.eyJ" + _BODY + r"{8,}\." + _BODY + r"+")),
    ("anthropic_key", _p(r"(?<![A-Za-z0-9_-])sk-ant-" + _BODY + r"{16,}")),
    ("openai_key", _p(r"(?<![A-Za-z0-9_-])sk-" + _BODY + r"{20,}")),
    ("stripe_key", _p(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("aws_key", _p(r"\bAKIA[0-9A-Z]{16}\b")),
    ("twilio_sid", _p(r"\b(?:AC|SK)[0-9a-f]{32}\b")),
    ("github_token", _p(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("github_token", _p(r"\bgithub_pat_[A-Za-z0-9_]{22,}")),
    ("gitlab_token", _p(r"\bgl(?:pat|oas|rt|dt|ptt|ft|imt|agent|soat|cbt|wt)-" + _BODY + r"{16,}")),
    ("slack_token", _p(r"\bxox[abeprs]-[A-Za-z0-9-]{10,}")),
    ("slack_token", _p(r"\bxapp-[A-Za-z0-9-]{10,}")),
    ("huggingface_token", _p(r"\bhf_[A-Za-z0-9]{30,}")),
    ("npm_token", _p(r"\bnpm_[A-Za-z0-9]{30,}")),
    ("pypi_token", _p(r"\bpypi-" + _BODY + r"{30,}")),
    ("supabase_key", _p(r"\bsb_secret_" + _BODY + r"{16,}")),
    ("supabase_key", _p(r"\bsbp_[a-f0-9]{30,}")),
    ("yk_key", _p(r"\byk_" + _BODY + r"{20,}")),
    ("google_key", _p(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("google_key", _p(r"(?<![A-Za-z0-9/])1//0" + _BODY + r"{30,}")),
    ("google_key", _p(r"\bGOCSPX-" + _BODY + r"{20,}")),
    ("azure_key", _p(r"AccountKey=[A-Za-z0-9+/=]{20,}")),
    ("cloudflare_key", _p(r"\bv1\.0-[a-f0-9]{20,}[A-Za-z0-9-]*")),
    ("cloudflare_key", _p(r"\bcf(?:oat|at|ut|k)_[A-Za-z0-9]{30,}")),
    ("cloudflare_header", _p(r"X-Auth-(?:Key|Email):[ \t]*[^\s'\"]+", re.I)),
    ("oauth_token", _p(r"\b(?:oauth_token|refresh_token)=[^\s&\"']+")),
    ("bearer_token", _p(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I)),
    # Secrets passed on a command line. A "keep" group stays visible so the command still reads.
    ("cli_password", _p(r"(?P<keep>\b(?:mysql|mysqldump|mysqladmin|mariadb)\b[^;&|\n]{0,200}?\s-p)" + _ARG)),
    ("cli_password", _p(r"(?P<keep>(?<![\w-])--(?:[\w-]*-)?(?:password|passwd|token|secret|api-key)(?:=|\s+))(?!-)"
                        + _ARG)),
    ("cli_password", _p(r"(?P<keep>\becho\s+(?:-n\s+)?)" + _ARG + r"(?=\s*\|\s*sudo\s+(?:-[A-Za-z]+\s+)*-[A-Za-z]*S\b)")),
    ("cli_password", _p(r"(?P<keep>\bsshpass\s+(?:-[A-Za-z]+\s+)*-p\s*)" + _ARG)),
    ("cli_password", _p(r"(?P<keep>\b(?:(?:docker|podman)\s+login|az\s+login)\b[^;&|\n]{0,200}?\s-p\s*)(?!-)" + _ARG)),
    ("cli_password", _p(r"(?P<keep>\bredis-cli\b[^;&|\n]{0,200}?\s-a\s*)(?!-)" + _ARG)),
    ("cli_password", _p(r"(?P<keep>\bopenssl\b[^;&|\n]{0,200}?\s-(?:k|pass)\s+)" + _ARG)),
    ("api_header", _p(r"(?P<keep>\b(?:X-Api-Key|Api-Key|X-Auth-Token|Private-Token|X-Access-Token):\s*)[^\s'\"]+",
                      re.I)),
    ("url_secret", _p(r"(?P<keep>(?<![A-Za-z0-9])(?:api_?key|access_token|client_secret|auth_token|secret)=)"
                      r"(?!\[REDACTED)[^\s&'\"]+", re.I)),
    ("env_assignment", _p(r"(?P<keep>\b[a-z0-9]+_(?:pass|passwd|pwd|secret|token)\s*=\s*)(?!\[REDACTED)" + _ENV_VALUE)),
    ("basic_auth", _p(r"(?P<keep>\bAuthorization:\s*(?:Basic|Token|Digest)\s+)[^\s'\"]+", re.I)),
    ("basic_auth", _p(r"""(?P<keep>\bcurl\b[^;&|\n]{0,200}?\s(?:-u\s*|--user(?:=|\s+))['"]?[^\s:'"]+:)[^\s'"]+""")),
    ("env_assignment", _p(
        r"""(?<![A-Za-z0-9_])["']?""" + _ENV_NAME + r"""["']?\s*[:=]\s*""" + _ENV_VALUE
    )),
    ("aws_secret", _p(r"(?P<keep>\baws_(?:secret_access_key|session_token)\s*(?:=\s*|\s+))[A-Za-z0-9/+=]{16,}", re.I)),
    ("password", _p(r"\bpassword\s*(?:is|:|=)\s*(?!\[REDACTED)[^\s,;]+", re.I)),
    ("email", _p(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,}")),
]


def _redact_orphan_ends(text):
    """Redact END markers whose BEGIN is missing, plus the base64 lines just
    before them. Walks backwards line by line so it stays linear."""
    out = []
    pos = 0
    for m in re.finditer(_PEM_END, text):
        if m.start() < pos:
            continue
        cut = probe = m.start()
        while probe > pos:
            nl = text.rfind("\n", pos, probe)
            line_start = pos if nl == -1 else nl + 1
            segment = text[line_start:probe].strip()
            if segment:
                if not _B64_LINE.fullmatch(segment):
                    break
                cut = line_start
            if nl == -1:
                break
            probe = nl
        out.append(text[pos:cut])
        out.append("[REDACTED:pem_key]")
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def redact(text):
    for kind, pattern in PATTERNS:
        if pattern.pattern == _PEM_END:
            text = _redact_orphan_ends(text)
        else:
            keep = r"\g<keep>" if "keep" in pattern.groupindex else ""
            text = pattern.sub(keep + "[REDACTED:%s]" % kind, text)
    return text
