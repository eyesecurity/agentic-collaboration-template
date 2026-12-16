#!/usr/bin/env python3
"""aws-guard: Claude Code PreToolUse hook for the Bash tool.

Purpose
    Keep Claude (and every subagent) from changing the customer's AWS account and from
    reading AWS secrets or credentials. The operator's AWS profile may have admin rights,
    so one wrong command could change production.

Decisions
    allow  read-only calls (describe-*, list-*, get-*, lookup-*, ...), `aws s3 ls`,
           downloads from S3 to the local machine, help, version, `configure list`.
    ask    anything that may change the account (create, delete, put, modify, invoke,
           s3 cp/sync to S3, s3 mv/rm/mb/rb, configure set, unknown operations), and any
           command that mentions aws but cannot be verified (eval, xargs, ssh, inline
           interpreter code, a heredoc fed to an interpreter, a shell reading stdin, variables that hold `aws`
           or an aws service/operation, parse errors). The person approves or refuses.
    deny   secret values and credentials: secretsmanager get-secret-value, ssm
           get-parameter* --with-decryption, kms decrypt / generate-data-key, sts
           assume-role* / get-session-token / get-federation-token, ecr get-login-password,
           configure export-credentials / get <key>, s3 presign, ec2 get-password-data,
           rds generate-db-auth-token, eks get-token and others (DENY_OPS), and any
           command that names ~/.aws/credentials or the SSO / CLI token caches.
    Deny beats ask beats allow when a command line holds several commands.

What it checks
    Direct calls, calls by path, global options anywhere (--profile, --region, ...),
    wrappers (sudo, env, timeout, nice, nohup, time, command, exec, watch, aws-vault
    exec), `sh -c` / `bash -lc`, command substitution ($(...), backticks, <(...)),
    pipelines, lists (; && || &) and newlines. Heredocs and here-strings fed to a
    shell are checked as scripts; fed to other commands (git, cat, tee) they are data,
    except for $(...) and backticks in an unquoted heredoc, which run.

What it cannot do
    - It cannot see inside script files (`bash x.sh`, `python3 x.py` that call aws or an
      AWS SDK themselves). The hard guarantee is a read-only identity on the AWS side.
    - It only sees the Bash tool. The Read tool can still open ~/.aws/credentials.
    - Commands the user types with `!` in the prompt do not pass through this hook.
      That is the human escape hatch.
    - It does not see a variable set in an earlier Bash call (`$A s3 rm ...` alone).
    - It reads the command text. It catches ~/.aws/credentials, globs under ~/.aws/ and
      `cd ~/.aws && cat credentials`, but not every way to reach a file (`find`
      without the word credentials, a script). Prefer SSO over long-lived keys.

Protocol
    stdin: hook JSON. Allow: exit 0, no output. Ask / deny: exit 0 with a JSON
    permissionDecision and the reason. Commands that mention aws are logged (decision,
    reasons, command with obvious secrets masked) to .claude/aws-guard.log, git-ignored.
    Invalid input or an internal error is denied (fail closed).

Tests: python3 -I .claude/hooks/test_aws_guard.py
"""

import datetime
import fnmatch
import json
import os
import re
import shlex
import sys

ALLOW, ASK, DENY = 0, 1, 2
MENTION = re.compile(r"\baws\b")
CRED_FILES = re.compile(r"\.aws/(credentials|sso/cache|cli/cache)")
PLACEHOLDER = "__SUBSTITUTION__"

GLOBAL_WITH_VALUE = {
    "--profile", "--region", "--output", "--endpoint-url", "--query", "--color",
    "--cli-read-timeout", "--cli-connect-timeout", "--ca-bundle", "--cli-binary-format",
}
GLOBAL_FLAGS = {
    "--debug", "--no-verify-ssl", "--no-paginate", "--no-sign-request", "--no-cli-pager",
    "--cli-auto-prompt", "--no-cli-auto-prompt",
}
READ_PREFIXES = ("describe-", "list-", "get-", "lookup-", "filter-", "search-",
                 "batch-get-", "head-", "simulate-")
READ_OPS = {"wait", "scan", "query"}
SERVICE_READ_OPS = {
    "logs": {"start-query", "stop-query", "get-query-results", "tail", "start-live-tail"},
    "sts": {"decode-authorization-message"},
}
DENY_OPS = {
    "secretsmanager": {"get-secret-value", "batch-get-secret-value"},
    "sts": {"assume-role", "assume-role-with-saml", "assume-role-with-web-identity",
            "assume-root", "get-session-token", "get-federation-token"},
    "ecr": {"get-login-password", "get-authorization-token", "get-login"},
    "ecr-public": {"get-login-password", "get-authorization-token"},
    "codeartifact": {"get-authorization-token"},
    "kms": {"decrypt", "generate-data-key", "generate-data-key-pair"},
    "ec2": {"get-password-data"},
    "rds": {"generate-db-auth-token"},
    "eks": {"get-token"},
    "sso": {"get-role-credentials"},
    "sso-oidc": {"create-token"},
    "cognito-identity": {"get-credentials-for-identity", "get-open-id-token",
                         "get-open-id-token-for-developer-identity"},
    "redshift": {"get-cluster-credentials", "get-cluster-credentials-with-iam"},
    "redshift-serverless": {"get-credentials"},
    "lightsail": {"get-instance-access-details", "download-default-key-pair"},
    "s3": {"presign"},
}
SSM_DECRYPT_OPS = {"get-parameter", "get-parameters", "get-parameters-by-path",
                   "get-parameter-history"}
CONFIG_SECRET_KEY = re.compile(r"secret|access_key|key_id|token", re.I)

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
INLINE_CODE_FLAGS = {"-c", "-e", "-E", "-p", "--eval", "--print", "-Command", "-command"}
INTERPRETERS = {"python", "python2", "python3", "perl", "ruby", "node", "php", "pwsh",
                "osascript", "lua", "tclsh"}
AWKS = {"awk", "gawk", "mawk", "nawk"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{", "time",
            "nohup", "builtin"}


class ParseError(Exception):
    pass


class Verdict:
    def __init__(self):
        self.level = ALLOW
        self.reasons = {ASK: [], DENY: []}

    def ask(self, why):
        self.level = max(self.level, ASK)
        self.reasons[ASK].append(why)

    def deny(self, why):
        self.level = DENY
        self.reasons[DENY].append(why)


def normalize(text):
    """Drop quotes and backslashes, so a\\ws, 'a'ws and aw""s still read as aws."""
    return re.sub(r"[\\'\"]", "", text)


def mentions(text):
    return bool(MENTION.search(normalize(text)))


def names_credentials(text):
    n = normalize(text)
    return bool(CRED_FILES.search(n) or re.search(r"\.aws/\S*[*?\[]", n) or
                (".aws" in n and re.search(r"\b(credentials|sso|cli/cache)\b", n)))


def dynamic(word):
    return "$" in word or "`" in word or PLACEHOLDER in word


# --- shell parsing -----------------------------------------------------------------------

def extract_substitutions(text):
    """Replace $(...), `...`, <(...) and >(...) with PLACEHOLDER; return (text, inners)."""
    out, inners, i, n = [], [], 0, len(text)
    squote = dquote = False
    while i < n:
        c = text[i]
        if c == "\\" and not squote:
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "'" and not dquote:
            squote = not squote
        elif c == '"' and not squote:
            dquote = not dquote
        elif not squote and (text.startswith("$(", i) or
                             (not dquote and text[i:i + 2] in ("<(", ">("))):
            depth, j, q = 1, i + 2, None
            while j < n and depth:
                ch = text[j]
                if q:
                    if ch == q:
                        q = None
                    elif ch == "\\" and q == '"':
                        j += 1
                elif ch in "'\"":
                    q = ch
                elif ch == "\\":
                    j += 1
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                j += 1
            if depth:
                raise ParseError("unbalanced $( or <(")
            inners.append(text[i + 2:j - 1])
            out.append(PLACEHOLDER)
            i = j
            continue
        elif c == "`" and not squote:
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise ParseError("unbalanced backtick")
            inners.append(text[i + 1:j])
            out.append(PLACEHOLDER)
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out), inners


HEREDOC = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
MARKER = re.compile(r"^__HEREDOC_(\d+)__$")


def extract_heredocs(text, bodies):
    """Cut heredoc bodies out of the text. Each `<<WORD` becomes a marker word that
    points into `bodies` as (body, expands); expands is False for a quoted WORD."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        pending = []

        def cut(m):
            pending.append(m)
            bodies.append(None)
            return " __HEREDOC_%d__ " % (len(bodies) - 1)

        line = HEREDOC.sub(lambda m: m.group(0) if m.start() > 0 and
                           line[m.start() - 1] == "<" else cut(m), line)
        out.append(line)
        i += 1
        first = len(bodies) - len(pending)
        for k, m in enumerate(pending):
            strip_tabs, quoted, word = m.group(1) == "-", bool(m.group(2)), m.group(3)
            body = []
            while i < len(lines):
                cur = lines[i].lstrip("\t") if strip_tabs else lines[i]
                i += 1
                if cur == word:
                    break
                body.append(cur)
            else:
                raise ParseError("heredoc %s has no end line" % word)
            bodies[first + k] = ("\n".join(body), not quoted)
    return "\n".join(out)


def split_commands(text, bodies=None):
    """Tokenize and split on ; & | ( ) and newlines; drop redirections and their targets."""
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError as e:
        raise ParseError(str(e))
    commands, cur, skip_next = [], [], False
    for t in tokens:
        if skip_next:
            if skip_next == "herestring":
                bodies[-1] = (t, False)
            skip_next = False
            continue
        if t and set(t) <= set(";&|()"):
            if cur:
                commands.append(cur)
            cur = []
        elif t == "<<<" and bodies is not None:
            bodies.append(None)
            cur.append("__HEREDOC_%d__" % (len(bodies) - 1))
            skip_next = "herestring"
        elif t and set(t) <= set("<>&"):
            skip_next = True
        else:
            cur.append(t)
    if cur:
        commands.append(cur)
    return commands


def analyze_script(text, v, depth):
    if depth > 8:
        v.ask("command nesting too deep to verify")
        return
    bodies = []
    try:
        flat = extract_heredocs(text, bodies) if "<<" in text else text
        flat, inners = extract_substitutions(flat)
        for body, expands in list(bodies):
            if expands:  # an unquoted heredoc runs $(...) and backticks in its body
                inners += extract_substitutions(body)[1]
        for inner in inners:
            analyze_script(inner, v, depth + 1)
        commands = split_commands(flat, bodies)
    except ParseError as e:
        if mentions(text):
            v.ask("could not parse the command safely (%s)" % e)
        return
    for words in commands:
        analyze_simple(words, v, depth, text, bodies)


def skip_options(words, i, with_value=()):
    while i < len(words) and words[i].startswith("-") and words[i] != "--":
        i += 2 if words[i] in with_value else 1
    return i


def analyze_simple(words, v, depth, full_text, bodies=()):
    # Heredocs and here-strings feed this command's stdin. They only matter when the
    # command runs its stdin as code: a shell, an interpreter, xargs, ssh, ...
    fed = [bodies[int(MARKER.match(w).group(1))][0] for w in words if MARKER.match(w)]
    words = [w for w in words if not MARKER.match(w)]
    fed_aws = any(mentions(b) for b in fed)
    while True:
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            if mentions(words[0].split("=", 1)[1]):
                v.ask("a variable holds 'aws'; the command it builds cannot be verified")
            words = words[1:]
        if not words:
            return
        head = os.path.basename(words[0])
        rest_text = " ".join(words[1:])
        if head in KEYWORDS:
            words = words[1:]
        elif head in ("sudo", "doas"):
            words = words[skip_options(words, 1, ("-u", "-g", "-h", "-p", "-C", "-U",
                                                  "-r", "-t", "-D")):]
        elif head == "env":
            i = 1
            while i < len(words):
                w = words[i]
                if w in ("-S", "--split-string"):
                    if mentions(" ".join(words[i:])):
                        v.ask("env -S builds a command from a string")
                    return
                if w in ("-u", "--unset", "-C", "--chdir"):
                    i += 2
                elif w.startswith("-"):
                    i += 1
                elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
                    if mentions(w.split("=", 1)[1]):
                        v.ask("a variable holds 'aws'")
                    i += 1
                else:
                    break
            words = words[i:]
        elif head == "timeout":
            i = skip_options(words, 1, ("-s", "--signal", "-k", "--kill-after"))
            words = words[i + 1:]
        elif head == "nice":
            i = skip_options(words, 1, ("-n",))
            words = words[i:]
        elif head in ("command", "exec", "stdbuf"):
            words = words[skip_options(words, 1, ("-a",)):]
        elif head == "watch":
            words = words[skip_options(words, 1, ("-n", "--interval")):]
        elif head == "aws-vault":
            if len(words) > 1 and words[1] == "exec":
                if "--" in words:
                    words = words[words.index("--") + 1:]
                else:
                    words = words[skip_options(words, 3):]
                if not words:
                    v.ask("aws-vault exec without a command opens a shell with credentials")
                    return
            else:
                v.ask("aws-vault %s may print credentials or change the vault"
                      % (words[1] if len(words) > 1 else ""))
                return
        elif head in ("xargs", "ssh", "eval", "source", ".", "find", "parallel", "su",
                      "script"):
            if mentions(rest_text) or fed_aws:
                v.ask("%s builds or runs an aws command that cannot be verified here" % head)
            return
        elif head in SHELLS:
            i, has_c = 1, False
            while i < len(words) and words[i][:1] in ("-", "+") and words[i] != "--":
                if not words[i].startswith("--") and "c" in words[i][1:]:
                    has_c = True
                i += 1
            if has_c:
                if i < len(words):
                    analyze_script(words[i], v, depth + 1)
                elif mentions(full_text):
                    v.ask("%s -c without a command" % head)
                if fed_aws:
                    v.ask("input fed to %s -c mentions aws" % head)
            elif i >= len(words) and fed:
                for body in fed:  # `bash <<EOF` / `bash <<< ...`: the body is the script
                    analyze_script(body, v, depth + 1)
            elif i >= len(words) and mentions(full_text):
                v.ask("%s reads commands from stdin; they cannot be verified" % head)
            elif fed_aws:
                v.ask("input fed to a %s script mentions aws" % head)
            return
        elif head in INTERPRETERS or re.match(r"^python3?\.\d+$", head):
            if "-m" in words:
                j = words.index("-m")
                if j + 1 < len(words) and words[j + 1] == "awscli":
                    analyze_aws(words[j + 2:], v)
                    return
            for j, w in enumerate(words[1:], 1):
                if w in INLINE_CODE_FLAGS and j + 1 < len(words) and mentions(words[j + 1]):
                    v.ask("inline %s code that mentions aws cannot be verified" % head)
            if fed_aws:
                v.ask("%s input that mentions aws cannot be verified" % head)
            return
        elif head in AWKS:
            i = skip_options(words, 1, ("-F", "-v", "-f"))
            if (i < len(words) and mentions(words[i])) or fed_aws:
                v.ask("awk code or input that mentions aws cannot be verified")
            return
        else:
            break
    if not words:
        return
    cmd = words[0]
    base = os.path.basename(cmd)
    if dynamic(cmd):
        if mentions(full_text) or "$'" in full_text:
            v.ask("the command name is computed at run time; it cannot be verified")
        return
    if any(c in base for c in "*?[") and fnmatch.fnmatchcase("aws", base):
        v.ask("the command name %s is a pattern that matches aws" % cmd)
        return
    if base == "aws":
        analyze_aws(words[1:], v)


# --- aws command line --------------------------------------------------------------------

def strip_globals(args):
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in GLOBAL_WITH_VALUE:
            i += 2
            continue
        if a in GLOBAL_FLAGS or a.split("=", 1)[0] in GLOBAL_WITH_VALUE:
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def analyze_aws(args, v):
    tokens = strip_globals(args)
    if not tokens or tokens[0] in ("--version", "help"):
        return
    svc = tokens[0]
    if svc.startswith("-"):
        v.ask("unexpected aws option %s" % svc)
        return
    op = tokens[1] if len(tokens) > 1 else None
    params = tokens[2:]
    if dynamic(svc) or (op is not None and dynamic(op)):
        v.ask("the aws service or operation is computed at run time")
        return
    name = "aws %s %s" % (svc, op or "")

    if svc == "configure":
        if op in ("list", "list-profiles"):
            return
        if op == "export-credentials":
            v.deny("aws configure export-credentials prints credentials")
        elif op == "get":
            if any(dynamic(p) for p in params):
                v.ask("aws configure get with a computed key")
            elif params and CONFIG_SECRET_KEY.search(params[0]):
                v.deny("aws configure get %s prints a credential" % params[0])
        else:
            v.ask("aws configure %s changes the local AWS configuration" % (op or "(interactive)"))
        return
    if op is None or params == ["help"] or op == "help":
        return
    if op.startswith("-"):
        v.ask("unexpected option %s after aws %s" % (op, svc))
        return
    if op in DENY_OPS.get(svc, ()):
        v.deny("%s returns a secret value or credentials" % name.strip())
        return
    if svc == "ssm" and op in SSM_DECRYPT_OPS:
        if "--with-decryption" in params:
            v.deny("%s --with-decryption returns secret values" % name.strip())
        elif any(dynamic(p) for p in params):
            v.ask("%s with computed arguments may decrypt values" % name.strip())
        return
    if svc == "s3":
        if op == "ls":
            return
        if op in ("cp", "sync"):
            positional = [p for p in params if not p.startswith("-")]
            s3_args = [p for p in params if "s3://" in p]
            if any(dynamic(p) for p in params):
                v.ask("%s with computed paths may write to S3" % name.strip())
            elif positional and positional[0].startswith("s3://") and len(s3_args) == 1:
                return  # download to the local machine
            else:
                v.ask("%s writes to S3" % name.strip())
            return
        v.ask("%s changes S3 (move, delete, create or remove buckets)" % name.strip())
        return
    if op in SERVICE_READ_OPS.get(svc, ()) or op in READ_OPS or op.startswith(READ_PREFIXES):
        return
    v.ask("%s is not on the read-only list and may change the account" % name.strip())


# --- hook protocol -----------------------------------------------------------------------

def evaluate(command):
    v = Verdict()
    if names_credentials(command):
        v.deny("the command names an AWS credential file or token cache (~/.aws/...)")
    try:
        analyze_script(command, v, 0)
    except RecursionError:
        v.deny("command nesting too deep to verify")
    except Exception as e:  # fail closed on any guard bug
        v.deny("guard error %s: %s" % (type(e).__name__, e))
    return v


def mask(command):
    command = re.sub(r"AKIA[0-9A-Z]{16}", "AKIA****", command)
    command = re.sub(r"(--(?:secret-string|secret-binary|password|plaintext|access-token|"
                     r"secret-access-key|session-token)[ =])(\S+)", r"\1****", command)
    return command[:2000]


def log_decision(data, command, v):
    try:
        base = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        os.makedirs(os.path.join(base, ".claude"), exist_ok=True)
        path = os.path.join(base, ".claude", "aws-guard.log")
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "decision": ("allow", "ask", "deny")[v.level],
            "reasons": v.reasons[DENY] or v.reasons[ASK],
            "session": data.get("session_id", ""),
            "command": mask(command),
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def emit(decision, reasons):
    if decision == "deny":
        reason = ("BLOCKED by aws-guard (.claude/hooks/aws_guard.py): " + "; ".join(reasons)
                  + ". Claude must not read AWS secrets or credentials in this project (the "
                    "operator's AWS profile may have admin rights). Do not work around this "
                    "guard or rephrase the command to get past it. If the action is really "
                    "needed, give the operator the exact command and let them run it "
                    "themselves with `! <command>`.")
        message = "aws-guard blocked a command: " + reasons[0]
    else:
        reason = ("aws-guard: " + "; ".join(reasons) + ". The operator's AWS profile may "
                  "have admin rights: approve only if this change to the customer's AWS "
                  "account is intended.")
        message = "aws-guard asks for approval: " + reasons[0]
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        },
        "systemMessage": message,
    }))


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except ValueError:
        emit("deny", ["hook input was not valid JSON"])
        return 0
    if data.get("tool_name", "Bash") != "Bash":
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if not isinstance(command, str):
        emit("deny", ["command is not a string"])
        return 0
    v = evaluate(command)
    if v.level != ALLOW or mentions(command):
        log_decision(data, command, v)
    if v.level == DENY:
        emit("deny", v.reasons[DENY])
    elif v.level == ASK:
        emit("ask", v.reasons[ASK])
    return 0


if __name__ == "__main__":
    sys.exit(main())
