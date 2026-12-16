#!/usr/bin/env python3
"""gcloud-guard: Claude Code PreToolUse hook for the Bash tool.

Purpose
    Keep Claude (and every subagent) read-only towards GCP. The operator's gcloud
    identity may have admin rights in the target organisation, so one wrong command
    could change production. This hook runs before every Bash tool call and blocks any GCP CLI call
    that is not on a read-only allow-list.

What it checks
    - gcloud, gsutil, bq, kubectl and terraform: called directly, by path, through
      `mac`/`macctl run`, sudo, env, nohup/timeout/..., `sh -c`, eval, ssh, orb, watch,
      trap, command substitution, heredocs and pipelines.
    - curl/wget/httpie calls to *.googleapis.com that send data or use a non-GET method.
    - Token printers (gcloud auth print-access-token, gke-gcloud-auth-plugin,
      docker-credential-gcloud): always blocked, so no bearer token reaches a script.
    - Fail closed: anything that mentions a GCP CLI but cannot be verified is blocked
      (interpreters such as python -c / awk system(), computed command names, variables
      that hold a CLI name, xargs/find -exec, parse errors, internal errors).

What it cannot do
    - It cannot see inside script files (`python3 foo.py` that calls gcloud itself).
      The hard guarantee is a read-only identity on the GCP side.
    - Commands the user types with `!` in the prompt do not pass through this hook.
      That is the human escape hatch: Claude hands over the exact command, the operator runs it.

Protocol
    stdin: hook JSON. Allow: exit 0, no output. Deny: exit 0 with a JSON
    permissionDecision "deny" and the reason. Every command that mentions a GCP CLI is
    logged (decision + command, bearer tokens masked) to .claude/gcloud-guard.log, which
    git ignores.

Tests: python3 -I .claude/hooks/test_gcloud_guard.py
"""

import datetime
import json
import os
import re
import sys

# --------------------------------------------------------------------------- detection

GCP_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-])(?:gcloud|gsutil|bq|kubectl|terraform|tofu)(?![A-Za-z0-9_\-])"
    r"|gke-gcloud-auth-plugin|docker-credential-gc(?:loud|r)"
    r"|googleapis\.com|google\.cloud|googleapiclient|google\.auth|google\.oauth2",
    re.IGNORECASE,
)
GOOGLEAPIS_RE = re.compile(r"googleapis\.com", re.IGNORECASE)


def squash(text):
    """Drop quotes and backslashes so g''cloud or g\\cloud still reads as gcloud."""
    return re.sub(r"[\"'\\]", "", text)


def mentions_gcp(text):
    return bool(text) and bool(GCP_RE.search(text) or GCP_RE.search(squash(text)))


# --------------------------------------------------------------------------- shell lexer

MAX_DEPTH = 25
WORD_END = set(" \t\n;&|()<>")
REDIR_RE = re.compile(r"\d*(?:&>>|&>|>>|>&|<&|<>|>\||<<<|<<-|<<|>|<)")
VAR_RE = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!\-])")
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")


class ParseError(Exception):
    pass


class Cmd:
    """One simple command. words/dyn are parallel lists."""

    __slots__ = ("words", "dyn", "raw", "stdin", "subs", "pipe_next")

    def __init__(self):
        self.words = []  # word values with quotes removed
        self.dyn = []  # word contains $-expansion or a command substitution
        self.raw = []  # raw source of words and redirections
        self.stdin = []  # (text, expands) from heredocs and here-strings
        self.subs = []  # parsed scripts of $(...), `...`, <(...), >(...)
        self.pipe_next = False

    def text(self):
        return " ".join(self.raw)


class Lexer:
    """Small bash-like lexer. Produces a script: list of pipelines, each a list of Cmd."""

    def __init__(self, s, depth=0):
        self.s = s
        self.n = len(s)
        self.i = 0
        self.depth = depth
        self.pending = []  # heredocs awaiting their body: (cmd, delim, strip_tabs, expands)

    def parse(self, in_sub=False):
        if self.depth > MAX_DEPTH:
            raise ParseError("nesting too deep")
        s = self.s
        script, pipeline = [], []
        state = {"cmd": Cmd(), "paren": 0}

        def end_cmd(pipe):
            nonlocal pipeline
            cmd = state["cmd"]
            if cmd.words or cmd.stdin or cmd.subs or cmd.raw:
                cmd.pipe_next = pipe
                pipeline.append(cmd)
            state["cmd"] = Cmd()
            if not pipe and pipeline:
                script.append(pipeline)
                pipeline = []

        while self.i < self.n:
            c = s[self.i]
            cmd = state["cmd"]
            if c in " \t":
                self.i += 1
                continue
            if s.startswith("\\\n", self.i):
                self.i += 2
                continue
            if c == "#":
                j = s.find("\n", self.i)
                self.i = self.n if j < 0 else j
                continue
            if c == "\n":
                self.i += 1
                end_cmd(False)
                self.read_heredocs()
                continue
            if c == ")":
                self.i += 1
                if in_sub and state["paren"] == 0:
                    end_cmd(False)
                    return script
                state["paren"] -= 1
                end_cmd(False)
                continue
            if c in "<>" and s.startswith("(", self.i + 1):  # process substitution
                self.i += 2
                self.depth += 1
                cmd.subs.append(self.parse(in_sub=True))
                self.depth -= 1
                cmd.raw.append(c + "(…)")
                continue
            if c == "(":
                self.i += 1
                state["paren"] += 1
                end_cmd(False)
                continue
            if s.startswith("&&", self.i) or s.startswith("||", self.i) or s.startswith(";;", self.i):
                self.i += 2
                end_cmd(False)
                continue
            if s.startswith("|&", self.i):
                self.i += 2
                end_cmd(True)
                continue
            if c == "|":
                self.i += 1
                end_cmd(True)
                continue
            if c == ";" or (c == "&" and not s.startswith("&>", self.i)):
                self.i += 1
                end_cmd(False)
                continue
            m = REDIR_RE.match(s, self.i)
            if m:
                op = m.group(0).lstrip("0123456789")
                self.i = m.end()
                self.skip_blanks()
                word, raw, _dyn, quoted = self.read_word(cmd)
                if word is None:
                    raise ParseError("redirection without a target")
                if op in ("<<", "<<-"):
                    self.pending.append((cmd, word, op == "<<-", not quoted))
                elif op == "<<<":
                    cmd.stdin.append((word, True))
                cmd.raw.append(op + raw)
                continue
            word, raw, dyn, _quoted = self.read_word(cmd)
            if word is None:
                raise ParseError("unexpected character %r" % c)
            cmd.words.append(word)
            cmd.dyn.append(dyn)
            cmd.raw.append(raw)

        if in_sub:
            raise ParseError("unterminated $( or <(")
        end_cmd(False)
        if pipeline:
            script.append(pipeline)
        self.read_heredocs()
        return script

    def skip_blanks(self):
        while self.i < self.n and self.s[self.i] in " \t":
            self.i += 1

    def read_heredocs(self):
        s = self.s
        while self.pending:
            cmd, delim, strip_tabs, expands = self.pending.pop(0)
            lines = []
            while self.i < self.n:
                j = s.find("\n", self.i)
                line = s[self.i:] if j < 0 else s[self.i:j]
                self.i = self.n if j < 0 else j + 1
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    break
                lines.append(line)
            body = "\n".join(lines)
            cmd.stdin.append((body, expands))
            if expands:
                cmd.subs.extend(find_subs(body, self.depth))

    def read_word(self, cmd):
        """Read one word at self.i. Returns (value, raw, dynamic, quoted) or (None, ...)."""
        s = self.s
        start = self.i
        out = []
        dyn = False
        quoted = False
        while self.i < self.n:
            c = s[self.i]
            if c in WORD_END:
                break
            if c == "\\":
                if self.i + 1 < self.n:
                    if s[self.i + 1] != "\n":
                        out.append(s[self.i + 1])
                        quoted = True
                    self.i += 2
                else:
                    self.i += 1
                continue
            if c == "'":
                j = s.find("'", self.i + 1)
                if j < 0:
                    raise ParseError("unterminated single quote")
                out.append(s[self.i + 1:j])
                self.i = j + 1
                quoted = True
                continue
            if c == '"':
                self.i += 1
                quoted = True
                while True:
                    if self.i >= self.n:
                        raise ParseError("unterminated double quote")
                    d = s[self.i]
                    if d == '"':
                        self.i += 1
                        break
                    if d == "\\" and self.i + 1 < self.n:
                        nxt = s[self.i + 1]
                        if nxt in '$`"\\':
                            out.append(nxt)
                        elif nxt != "\n":
                            out.append("\\" + nxt)
                        self.i += 2
                        continue
                    if d in "$`":
                        dyn = self.expansion(cmd, out) or dyn
                        continue
                    out.append(d)
                    self.i += 1
                continue
            if c in "$`":
                dyn = self.expansion(cmd, out) or dyn
                continue
            out.append(c)
            self.i += 1
        if self.i == start:
            return None, "", False, False
        return "".join(out), s[start:self.i], dyn, quoted

    def expansion(self, cmd, out):
        """Handle $..., `...` at self.i. Appends text to out; returns True if dynamic."""
        s = self.s
        i = self.i
        if s[i] == "`":
            j = i + 1
            buf = []
            while j < self.n and s[j] != "`":
                if s[j] == "\\" and j + 1 < self.n:
                    buf.append(s[j + 1])
                    j += 2
                    continue
                buf.append(s[j])
                j += 1
            if j >= self.n:
                raise ParseError("unterminated backtick")
            cmd.subs.append(Lexer("".join(buf), self.depth + 1).parse())
            out.append("$(…)")
            self.i = j + 1
            return True
        if s.startswith("$((", i):
            level = 0
            j = i + 1
            while j < self.n:
                if s[j] == "(":
                    level += 1
                elif s[j] == ")":
                    level -= 1
                    if level == 0:
                        break
                j += 1
            if j >= self.n:
                raise ParseError("unterminated $((")
            text = s[i:j + 1]
            cmd.subs.extend(find_subs(text[3:-2], self.depth))
            out.append(text)
            self.i = j + 1
            return True
        if s.startswith("$(", i):
            self.i = i + 2
            self.depth += 1
            cmd.subs.append(self.parse(in_sub=True))
            self.depth -= 1
            out.append("$(…)")
            return True
        if s.startswith("${", i):
            j = s.find("}", i)
            if j < 0:
                raise ParseError("unterminated ${")
            cmd.subs.extend(find_subs(s[i + 2:j], self.depth))
            out.append(s[i:j + 1])
            self.i = j + 1
            return True
        if s.startswith("$'", i):
            j = i + 2
            while j < self.n and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            if j >= self.n:
                raise ParseError("unterminated $'")
            out.append(s[i:j + 1])
            self.i = j + 1
            return True
        m = VAR_RE.match(s, i)
        if m:
            out.append(m.group(0))
            self.i = m.end()
            return True
        out.append("$")
        self.i = i + 1
        return False


def find_subs(text, depth):
    """Find and parse $(...) and `...` inside expanding text (heredoc bodies etc.)."""
    subs = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if text.startswith("$((", i):
            j = text.find("))", i + 3)
            i = n if j < 0 else j + 2
            continue
        if text.startswith("$(", i):
            lx = Lexer(text, depth + 1)
            lx.i = i + 2
            subs.append(lx.parse(in_sub=True))
            i = lx.i
            continue
        if ch == "`":
            j = i + 1
            buf = []
            while j < n and text[j] != "`":
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise ParseError("unterminated backtick")
            subs.append(Lexer("".join(buf), depth + 1).parse())
            i = j + 1
            continue
        i += 1
    return subs


def parse_string(text, depth):
    return Lexer(text, depth + 1).parse()


# --------------------------------------------------------------------------- policy tables

GCLOUD_VALUE_FLAGS = {
    "--account", "--billing-project", "--configuration", "--flatten", "--format",
    "--impersonate-service-account", "--project", "--verbosity", "--trace-token",
    "--access-token-file", "--filter", "--limit", "--page-size", "--sort-by", "--zone",
    "--region", "--location", "--freshness", "--order", "--secret", "--iam-account",
    "--organization", "--folder", "--scope", "--asset-types", "--keyring", "--service",
    "--cluster", "--namespace", "--bucket", "--view", "--role", "--version", "--platform",
    "--instance", "--database", "--dataset", "--topic", "--subscription", "--repository",
    "--job", "--service-account", "--resource-types", "--query", "--content-type",
    "--log-filter", "--member", "--type", "--key", "--keyring", "--location", "--uri",
    "--bucket-name", "--zones", "--regions", "--level", "--severity",
}
READ_VERBS = {
    "list", "describe", "read", "tail", "ls", "cat", "du", "hash", "get", "get-value",
    "search-all-resources", "search-all-iam-policies", "analyze-iam-policy",
    "test-iam-permissions", "wait", "info", "version",
}
READ_PREFIXES = ("list-", "get-", "describe-", "search-")
TOKEN_VERBS = {"get-credentials", "get-token", "get-login-token", "access-token", "configure-docker"}
TOKEN_PREFIXES = ("print-", "sign-", "generate-", "exchange-")
SECRET_VERBS = {
    "access", "decrypt", "encrypt", "asymmetric-decrypt", "asymmetric-sign", "mac-sign",
    "mac-verify", "raw-decrypt", "raw-encrypt",
}
WRITE_VERBS = {
    "create", "delete", "update", "patch", "set", "unset", "add", "remove", "enable",
    "disable", "deploy", "destroy", "restore", "undelete", "start", "stop", "reset",
    "restart", "resize", "suspend", "resume", "cancel", "execute", "run", "call", "invoke",
    "submit", "publish", "pull", "ack", "acknowledge", "seek", "import", "export", "copy",
    "cp", "mv", "move", "rm", "rsync", "login", "revoke", "activate",
    "activate-service-account", "rename", "init", "install", "reinstall", "apply",
    "attach", "detach", "upgrade", "rollback", "promote", "failover", "switchover",
    "repair", "recreate", "ssh", "scp", "connect", "tunnel", "proxy", "exec", "write",
    "clone", "transfer", "migrate", "approve", "reject", "release", "abort", "retry",
    "rerun", "purge", "trigger", "backup", "rotate", "redeploy", "rollout", "bind",
    "unbind", "link", "unlink", "register", "unregister", "subscribe", "unsubscribe",
    "lock", "unlock", "pause", "unpause", "renew", "upload", "download", "deliver",
    "reboot", "simulate", "split", "merge", "abandon-instances", "update-traffic",
}
WRITE_PREFIXES = (
    "add-", "remove-", "set-", "unset-", "create", "delete", "update", "enable", "disable",
    "reset", "start", "stop", "import", "export", "deploy", "restore", "attach", "detach",
    "move", "copy", "rotate", "upload", "download", "recreate", "resize", "abandon",
    "apply", "migrate", "promote", "rollback", "reboot", "simulate", "bulk-", "batch-",
    "patch", "undelete", "suspend", "resume", "execute", "cancel", "replace", "modify-",
)
STRONG_WRITE = {
    "create", "delete", "update", "patch", "destroy", "deploy", "undelete", "rm",
    "add-iam-policy-binding", "remove-iam-policy-binding", "set-iam-policy", "disable",
    "enable", "add", "remove", "set", "unset",
}
RELEASE_TRACKS = {"alpha", "beta", "preview"}

GSUTIL_READ = {"ls", "cat", "du", "stat", "hash", "version", "help"}
GSUTIL_GET_GROUPS = {
    "acl", "iam", "defacl", "label", "lifecycle", "logging", "versioning", "cors", "web",
    "retention", "ubla", "pap", "rpo", "autoclass", "requesterpays", "defstorageclass",
    "kms", "notification", "hmac", "bucketpolicyonly",
}
BQ_VALUE_FLAGS = {
    "--project_id", "--dataset_id", "--location", "--format", "--api", "--api_version",
    "--credential_file", "--bigqueryrc", "--job_id", "--max_rows_per_request", "--apilog",
    "--application_default_credential_file", "--service_account",
    "--service_account_credential_file", "--service_account_private_key_file", "--trace",
    "--httplib2_debuglevel", "--discovery_file", "--ca_certificates_file",
    "--proxy_address", "--proxy_port", "--proxy_username", "--proxy_password",
    "--quota_project_id", "--universe_domain",
}
BQ_READ = {"ls", "show", "head", "version", "help", "info", "get-iam-policy"}
KUBECTL_VALUE_FLAGS = {
    "-n", "--namespace", "--context", "--cluster", "--kubeconfig", "--user", "-s",
    "--server", "--token", "--as", "--as-group", "--as-uid", "--request-timeout",
    "--cache-dir", "--certificate-authority", "--client-certificate", "--client-key",
    "--tls-server-name", "--password", "--username", "-v", "--v", "--log-file",
    "--vmodule", "-o", "--output", "-l", "--selector", "-c", "--container",
    "--field-selector", "--sort-by", "-f", "--filename", "-L", "--label-columns",
    "--template", "--chunk-size", "--tail", "--since", "--since-time", "--limit-bytes",
    "--max-log-requests", "--profile", "--profile-output",
}
KUBECTL_READ = {
    "get", "describe", "logs", "top", "explain", "api-resources", "api-versions",
    "version", "cluster-info", "events", "help", "options",
}
KUBECTL_SUB_READ = {
    "auth": {"can-i", "whoami"},
    "config": {"view", "get-contexts", "current-context", "get-clusters", "get-users"},
}
TERRAFORM_READ = {"version", "fmt", "validate", "show", "output", "providers", "graph",
                  "console", "help", "-help", "--help", "-version", "--version"}
TERRAFORM_SUB_READ = {"state": {"list", "show"}, "workspace": {"list", "show"}}

TOKEN_TOOLS = {"gke-gcloud-auth-plugin", "docker-credential-gcloud", "docker-credential-gcr"}

KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!",
            "{", "}", "esac"}
INERT = {
    "grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "echo", "printf", "cat", "tac",
    "bat", "less", "more", "head", "tail", "wc", "ls", "ll", "stat", "file", "which",
    "type", "whereis", "whatis", "man", "diff", "cmp", "comm", "sort", "uniq", "cut", "tr",
    "tee", "nl", "column", "fold", "fmt", "paste", "jq", "yq", "sed", "git", "gh", "rm",
    "cp", "mv", "mkdir", "rmdir", "touch", "chmod", "chown", "ln", "basename", "dirname",
    "realpath", "readlink", "date", "sha256sum", "shasum", "sha1sum", "md5sum", "md5",
    "b2sum", "cksum", "true", "false", "test", "[", "[[", "cd", "pwd", "pushd", "popd",
    "sleep", "wait", "printenv", "du", "df", "tree", "xxd", "od", "hexdump", "strings",
    "iconv", "seq", "uname", "hostname", "id", "whoami", "unset", "exit", "return",
    "shift", "read", "open", "pbcopy", "column", "numfmt", "zip", "unzip", "gzip",
    "gunzip", "zcat", "xz", "tar", "base64", "openssl", "envsubst", "unalias",
}
INDIRECTION = {"export", "declare", "local", "readonly", "typeset", "alias", "set",
               "function", "hash"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "ash", "mksh", "csh", "tcsh"}
INTERP_RE = re.compile(r"^(?:python[0-9.]*|pypy[0-9.]*|node|nodejs|deno|bun|perl[0-9.]*|"
                       r"ruby|php|lua|tclsh|rscript|osascript|pwsh|powershell)$")
INTERP_CODE_FLAGS = {"-c", "-e", "-E", "-r", "--eval", "-p", "--print", "-m", "--command"}
AWK_RE = re.compile(r"^[gm]?awk$")
HTTP_TOOLS = {"curl", "wget", "http", "https", "xh", "httpie"}

INERT_KIND, OTHER_KIND, STDIN_EXEC_KIND, GCP_KIND = "inert", "other", "stdin-exec", "gcp"


# --------------------------------------------------------------------------- analysis

class Verdict:
    def __init__(self):
        self.denials = []
        self.allowed = []

    def deny(self, reason):
        if reason not in self.denials:
            self.denials.append(reason)


def analyze_script(script, v, depth):
    if depth > MAX_DEPTH:
        v.deny("command nesting too deep to verify")
        return
    for pipeline in script:
        analyze_pipeline(pipeline, v, depth)


def analyze_pipeline(pipeline, v, depth):
    for idx, cmd in enumerate(pipeline):
        kind = analyze_cmd(cmd, v, depth)
        if kind == STDIN_EXEC_KIND and idx > 0:
            upstream = pipeline[:idx]
            if any(mentions_gcp(c.text()) or any(mentions_gcp(t) for t, _ in c.stdin)
                   for c in upstream):
                v.deny("a pipeline feeds text that mentions a GCP CLI into a program that "
                       "executes its input")


def analyze_cmd(cmd, v, depth):
    for sub in cmd.subs:
        analyze_script(sub, v, depth + 1)
    words, dyn = list(cmd.words), list(cmd.dyn)
    while words and ASSIGN_RE.match(words[0]):
        if mentions_gcp(words[0]):
            v.deny("a variable assignment holds a GCP CLI name (%s); indirection is not "
                   "allowed" % words[0][:80])
        words.pop(0)
        dyn.pop(0)
    if not words:
        return OTHER_KIND
    return resolve(words, dyn, cmd, v, depth, dynamic_args=False)


def skip_opts(words, i, value_flags=(), npos=0):
    """Skip wrapper options starting at i; then skip npos positionals. Returns index."""
    while i < len(words):
        w = words[i]
        if w == "--":
            i += 1
            break
        if w in value_flags:
            i += 2
            continue
        if w.startswith("-") and len(w) > 1:
            i += 1
            continue
        break
    return min(i + npos, len(words))


def stdin_texts_as_shell(cmd, v, depth):
    for text, _expands in cmd.stdin:
        if mentions_gcp(text):
            analyze_script(parse_string(text, depth), v, depth + 1)


def resolve(words, dyn, cmd, v, depth, dynamic_args):
    """Walk wrappers until the real program; check it. Returns a pipeline kind."""
    while words:
        head_raw = words[0]
        if dyn[0]:
            if mentions_gcp(" ".join(words)) or mentions_gcp(cmd.text()):
                v.deny("the program name is computed at run time and the command mentions "
                       "a GCP CLI")
            return OTHER_KIND
        head = os.path.basename(head_raw).lower()

        if head in KEYWORDS:
            words, dyn = words[1:], dyn[1:]
            continue

        if head in TOKEN_TOOLS:
            v.deny("%s prints GCP access tokens" % head)
            return GCP_KIND
        if head in ("gcloud", "gsutil", "bq", "kubectl", "terraform", "tofu"):
            if dynamic_args:
                v.deny("%s gets arguments at run time (xargs, find -exec or parallel); use "
                       "a for-loop with explicit commands" % head)
                return GCP_KIND
            CHECKERS[head](words[1:], dyn[1:], v)
            return GCP_KIND

        # ---- wrappers that run the rest of the words as a command
        if head == "mac" or head == "macctl":
            i = 1
            if head == "macctl":
                if len(words) > 1 and words[1] in ("run", "exec", "shell"):
                    i = 2
                elif len(words) > 1:
                    return OTHER_KIND if not mentions_gcp(" ".join(words)) else \
                        _unverifiable(v, head)
            if len(words) > i and words[i] in ("run", "exec", "shell") and head == "mac":
                i += 1
            i = skip_opts(words, i)
            if i >= len(words):
                stdin_texts_as_shell(cmd, v, depth)
                return STDIN_EXEC_KIND
            words, dyn = words[i:], dyn[i:]
            continue
        if head in ("sudo", "doas"):
            vf = {"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "--user",
                  "--group", "--host", "--prompt", "--close-from", "--chdir", "--role",
                  "--type", "--other-user", "--command-timeout"}
            i = skip_opts(words, 1, vf)
            if i >= len(words):
                stdin_texts_as_shell(cmd, v, depth)
                return STDIN_EXEC_KIND
            words, dyn = words[i:], dyn[i:]
            continue
        if head == "env":
            i = 1
            while i < len(words):
                w = words[i]
                if w in ("-u", "--unset", "-C", "--chdir", "-P"):
                    i += 2
                    continue
                if w in ("-S", "--split-string") or w.startswith(("-S", "--split-string=")):
                    rest = words[i + 1:] if w in ("-S", "--split-string") else \
                        [w.split("=", 1)[1] if "=" in w else w[2:]] + words[i + 1:]
                    analyze_script(parse_string(" ".join(rest), depth), v, depth + 1)
                    return OTHER_KIND
                if w.startswith("-") and len(w) > 1:
                    i += 1
                    continue
                if ASSIGN_RE.match(w):
                    if mentions_gcp(w):
                        v.deny("env sets a variable that holds a GCP CLI name")
                    i += 1
                    continue
                break
            if i >= len(words):
                return INERT_KIND
            words, dyn = words[i:], dyn[i:]
            continue
        if head == "command":
            if len(words) > 1 and words[1] in ("-v", "-V"):
                return INERT_KIND
            i = skip_opts(words, 1)
            words, dyn = words[i:], dyn[i:]
            continue
        if head in ("builtin", "nohup", "setsid", "unbuffer", "chronic", "nocache",
                    "torsocks", "caffeinate", "stdbuf", "nice", "ionice", "exec", "time",
                    "coproc"):
            vf = {"-n", "--adjustment", "-c", "--class", "--classdata", "-p", "-P", "-u",
                  "-i", "-o", "-e", "-a", "-t", "-w", "-f"}
            if head in ("time",):
                vf = {"-f", "-o", "--format", "--output"}
            if head in ("caffeinate",):
                vf = {"-t", "-w"}
            i = skip_opts(words, 1, vf)
            if i >= len(words):
                return INERT_KIND
            words, dyn = words[i:], dyn[i:]
            continue
        if head in ("timeout", "gtimeout"):
            i = skip_opts(words, 1, {"-s", "--signal", "-k", "--kill-after"}, npos=1)
            words, dyn = words[i:], dyn[i:]
            continue
        if head == "flock":
            i = skip_opts(words, 1, {"-w", "--timeout", "-E", "--conflict-exit-code"}, npos=1)
            if i < len(words) and words[i] in ("-c", "--command"):
                text = " ".join(words[i + 1:i + 2])
                analyze_script(parse_string(text, depth), v, depth + 1)
                return OTHER_KIND
            words, dyn = words[i:], dyn[i:]
            continue
        if head == "watch":
            i = skip_opts(words, 1, {"-n", "--interval", "-d", "--differences", "-q",
                                      "--equexit"})
            analyze_script(parse_string(" ".join(words[i:]), depth), v, depth + 1)
            return OTHER_KIND
        if head in ("xargs", "parallel"):
            vf = {"-I", "-i", "-n", "-P", "-L", "-l", "-d", "-E", "-e", "-s", "-a",
                  "--max-args", "--max-procs", "--delimiter", "--arg-file", "--replace",
                  "--max-lines", "--eof", "--max-chars", "-j", "--jobs"}
            i = skip_opts(words, 1, vf)
            if i >= len(words):
                return INERT_KIND
            words, dyn = words[i:], dyn[i:]
            dynamic_args = True
            # xargs feeds stdin into the command line: a stdin executor for the pipeline
            kind = resolve(words, dyn, cmd, v, depth, dynamic_args=True)
            return STDIN_EXEC_KIND if kind != INERT_KIND else kind
        if head == "find":
            for k, w in enumerate(words):
                if w in ("-exec", "-execdir", "-ok", "-okdir"):
                    inner = []
                    inner_dyn = []
                    for w2, d2 in zip(words[k + 1:], dyn[k + 1:]):
                        if w2 in (";", "+"):
                            break
                        inner.append(w2)
                        inner_dyn.append(d2)
                    if inner:
                        resolve(inner, inner_dyn, cmd, v, depth, dynamic_args=True)
            return INERT_KIND
        if head == "eval":
            analyze_script(parse_string(" ".join(words[1:]), depth), v, depth + 1)
            return OTHER_KIND
        if head == "trap":
            if len(words) > 1:
                analyze_script(parse_string(words[1], depth), v, depth + 1)
            return OTHER_KIND
        if head in SHELLS or (head == "busybox" and len(words) > 1 and words[1] in SHELLS):
            if head == "busybox":
                words, dyn = words[1:], dyn[1:]
            i = 1
            cflag = False
            while i < len(words):
                w = words[i]
                if w == "--":
                    i += 1
                    break
                if w in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                    i += 2
                    continue
                if (w.startswith("-") or w.startswith("+")) and len(w) > 1:
                    if not w.startswith("--") and "c" in w[1:]:
                        cflag = True
                    i += 1
                    continue
                break
            rest = words[i:]
            if cflag:
                if not rest:
                    v.deny("shell -c without a command string")
                    return OTHER_KIND
                analyze_script(parse_string(rest[0], depth), v, depth + 1)
                return OTHER_KIND
            if not rest or rest[0] == "-":
                stdin_texts_as_shell(cmd, v, depth)
                return STDIN_EXEC_KIND
            if mentions_gcp(" ".join(words)):
                return _unverifiable(v, head)
            return OTHER_KIND
        if head in ("source", "."):
            if mentions_gcp(" ".join(words)) or any(mentions_gcp(t) for t, _ in cmd.stdin):
                return _unverifiable(v, head)
            return OTHER_KIND
        if head == "ssh":
            vf = {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O",
                  "-o", "-p", "-Q", "-R", "-S", "-W", "-w", "-B"}
            i = skip_opts(words, 1, vf, npos=1)
            if i >= len(words):
                stdin_texts_as_shell(cmd, v, depth)
                return STDIN_EXEC_KIND
            analyze_script(parse_string(" ".join(words[i:]), depth), v, depth + 1)
            return OTHER_KIND
        if head in ("orb", "orbctl"):
            vf = {"-m", "--machine", "-u", "--user", "-w", "--workdir", "-p", "--path"}
            i = skip_opts(words, 1, vf)
            if i < len(words) and words[i] in ("run", "exec", "shell"):
                i = skip_opts(words, i + 1, vf)
            elif i < len(words) and words[i] in (
                    "list", "ls", "start", "stop", "restart", "create", "delete", "rm",
                    "info", "logs", "config", "push", "pull", "default", "update",
                    "version", "status", "clone", "rename", "export", "import", "docker",
                    "k8s", "help", "completion", "reset", "migrate", "report"):
                if mentions_gcp(" ".join(words)):
                    return _unverifiable(v, head)
                return OTHER_KIND
            if i >= len(words):
                stdin_texts_as_shell(cmd, v, depth)
                return STDIN_EXEC_KIND
            words, dyn = words[i:], dyn[i:]
            continue

        # ---- leaves
        if head in INDIRECTION:
            if mentions_gcp(" ".join(words[1:])):
                v.deny("%s stores a GCP CLI name; indirection is not allowed" % head)
            return OTHER_KIND
        if head in HTTP_TOOLS:
            check_http(head, words, v)
            return OTHER_KIND
        if AWK_RE.match(head):
            prog = " ".join(words[1:])
            if ("system" in prog or "|" in prog) and (mentions_gcp(prog) or any(
                    mentions_gcp(t) for t, _ in cmd.stdin)):
                return _unverifiable(v, head)
            return INERT_KIND
        if head in INERT:
            return INERT_KIND
        if INTERP_RE.match(head):
            return check_interpreter(head, words, cmd, v)
        # unknown program
        if mentions_gcp(" ".join(words)) or any(mentions_gcp(t) for t, _ in cmd.stdin):
            return _unverifiable(v, head)
        return OTHER_KIND
    return OTHER_KIND


def _unverifiable(v, head):
    v.deny("cannot verify what '%s' does with the GCP CLI it mentions (interpreter, script "
           "or unknown program)" % head)
    return OTHER_KIND


def check_interpreter(head, words, cmd, v):
    code_given = False
    script_given = False
    i = 1
    while i < len(words):
        w = words[i]
        if w in INTERP_CODE_FLAGS:
            code_given = True
            break
        if w == "-":
            break
        if w.startswith("-"):
            if head.startswith("python") and w in ("-W", "-X", "-Q"):
                i += 2
                continue
            i += 1
            continue
        script_given = True
        break
    if mentions_gcp(" ".join(words)):
        return _unverifiable(v, head)
    if not code_given and not script_given:
        if any(mentions_gcp(t) for t, _ in cmd.stdin):
            return _unverifiable(v, head)
        return STDIN_EXEC_KIND
    return OTHER_KIND


def split_flags(args, dyn, value_flags):
    """Return (positionals as (word, dyn), flags list). Unknown --flags are taken as boolean."""
    pos = []
    flags = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(zip(args[i + 1:], dyn[i + 1:]))
            break
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            flags.append(name)
            if "=" not in a and name in value_flags:
                i += 2
                continue
            i += 1
            continue
        if a.startswith("-") and len(a) > 1:
            flags.append(a)
            if a in value_flags:
                i += 2
                continue
            i += 1
            continue
        pos.append((a, dyn[i]))
        i += 1
    return pos, flags


def classify_verb(w):
    w = w.lower()
    if w in TOKEN_VERBS or w.startswith(TOKEN_PREFIXES):
        return "token"
    if w in SECRET_VERBS:
        return "secret"
    if w in READ_VERBS or w.startswith(READ_PREFIXES):
        return "read"
    if w in WRITE_VERBS or w.startswith(WRITE_PREFIXES):
        return "write"
    return None


def local_destination(pos_words):
    if not pos_words:
        return False
    dest = pos_words[-1]
    return "://" not in dest


def check_gcloud(args, dyn, v):
    pos, flags = split_flags(args, dyn, GCLOUD_VALUE_FLAGS)
    if "--flags-file" in flags:
        v.deny("gcloud --flags-file hides the real flags")
        return
    if "--help" in flags or "-h" in flags:
        return
    words = [w for w, _ in pos]
    dyns = [d for _, d in pos]
    while words and words[0].lower() in RELEASE_TRACKS:
        words, dyns = words[1:], dyns[1:]
    if not words:
        return  # bare gcloud / --version prints info only
    if dyns[0]:
        v.deny("gcloud command group is computed at run time")
        return
    top = words[0].lower()
    if top in ("help", "topic", "info", "version", "cheat-sheet"):
        return
    verb_idx = None
    cls = None
    for k in range(1, len(words)):
        if dyns[k]:
            v.deny("gcloud command word '%s' is computed at run time" % words[k])
            return
        cls = classify_verb(words[k])
        if cls:
            verb_idx = k
            break
    cmdline = "gcloud " + " ".join(words[:verb_idx + 1 if verb_idx is not None else 3])
    if verb_idx is None:
        v.deny("could not find a read-only verb in '%s'" % cmdline)
        return
    verb = words[verb_idx].lower()
    if cls == "token":
        v.deny("'%s' prints or mints credentials" % cmdline)
        return
    if cls == "secret":
        v.deny("'%s' reveals secret or key material; the operator runs these themselves "
               "so the access is logged in the shared state file" % cmdline)
        return
    if cls == "write":
        if top == "storage" and verb == "cp" and local_destination(words[verb_idx + 1:]):
            v.allowed.append(cmdline + " (download)")
            return
        v.deny("'%s' changes GCP state" % cmdline)
        return
    for w in words[verb_idx + 1:]:
        if w.lower() in STRONG_WRITE:
            v.deny("'%s' has a write verb ('%s') among its arguments" % (cmdline, w))
            return
    v.allowed.append(cmdline)


def check_gsutil(args, dyn, v):
    i = skip_opts(args, 0, {"-u", "-o", "-h", "-i"})
    if i >= len(args):
        return
    if dyn[i]:
        v.deny("gsutil command is computed at run time")
        return
    sub = args[i].lower()
    rest = args[i + 1:]
    pos = [w for w in rest if not w.startswith("-")]
    if sub in GSUTIL_READ or "--help" in rest or "-h" in rest:
        v.allowed.append("gsutil " + sub)
        return
    if sub in GSUTIL_GET_GROUPS:
        if pos and pos[0].lower() in ("get", "list"):
            v.allowed.append("gsutil %s %s" % (sub, pos[0]))
            return
        v.deny("'gsutil %s %s' changes bucket settings" % (sub, pos[0] if pos else ""))
        return
    if sub == "cp" and len(pos) >= 2 and local_destination(pos):
        v.allowed.append("gsutil cp (download)")
        return
    v.deny("'gsutil %s' writes to or deletes from Cloud Storage" % sub)


def check_bq(args, dyn, v):
    pos, flags = split_flags(args, dyn, BQ_VALUE_FLAGS)
    if any(f.startswith("--flagfile") for f in flags):
        v.deny("bq --flagfile hides the real flags")
        return
    if not pos:
        return
    if pos[0][1]:
        v.deny("bq command is computed at run time")
        return
    sub = pos[0][0].lower()
    if sub in BQ_READ or "--help" in flags:
        v.allowed.append("bq " + sub)
        return
    v.deny("'bq %s' is not on the read-only list (bq query can run DML/DDL and bills the "
           "project owner)" % sub)


def check_kubectl(args, dyn, v):
    pos, flags = split_flags(args, dyn, KUBECTL_VALUE_FLAGS)
    if not pos:
        return
    if pos[0][1]:
        v.deny("kubectl verb is computed at run time")
        return
    verb = pos[0][0].lower()
    if "--help" in flags or "-h" in flags:
        return
    if verb in KUBECTL_READ:
        v.allowed.append("kubectl " + verb)
        return
    if verb in KUBECTL_SUB_READ:
        sub = pos[1][0].lower() if len(pos) > 1 else ""
        if sub in KUBECTL_SUB_READ[verb]:
            v.allowed.append("kubectl %s %s" % (verb, sub))
            return
        v.deny("'kubectl %s %s' is not read-only" % (verb, sub))
        return
    v.deny("'kubectl %s' can change the cluster" % verb)


def check_terraform(args, dyn, v):
    pos, flags = split_flags(args, dyn, set())
    if not pos:
        return
    sub = pos[0][0].lower()
    if sub in TERRAFORM_READ or "-help" in flags or "--help" in flags:
        v.allowed.append("terraform " + sub)
        return
    if sub in TERRAFORM_SUB_READ:
        sub2 = pos[1][0].lower() if len(pos) > 1 else ""
        if sub2 in TERRAFORM_SUB_READ[sub]:
            v.allowed.append("terraform %s %s" % (sub, sub2))
            return
    v.deny("'terraform %s' can change infrastructure or remote state" % sub)


CHECKERS = {
    "gcloud": check_gcloud,
    "gsutil": check_gsutil,
    "bq": check_bq,
    "kubectl": check_kubectl,
    "terraform": check_terraform,
    "tofu": check_terraform,
}


def check_http(head, words, v):
    if not GOOGLEAPIS_RE.search(squash(" ".join(words))):
        return
    if head in ("http", "https", "xh", "httpie"):
        v.deny("%s to googleapis.com is not allowed (use read-only gcloud)" % head)
        return
    method = ""
    sends_data = False
    for k, w in enumerate(words[1:], 1):
        if head == "curl":
            if w in ("-X", "--request"):
                method = words[k + 1] if k + 1 < len(words) else ""
            elif w.startswith("--request="):
                method = w.split("=", 1)[1]
            elif w.startswith("-X") and not w.startswith("--"):
                method = w[2:]
            elif w.startswith(("--data", "--json", "--form", "--upload-file")):
                sends_data = True
            elif re.match(r"^-[A-Za-z]*[dFT]", w) and not w.startswith("--"):
                sends_data = True
        else:  # wget
            if w.startswith(("--post-data", "--post-file", "--body-data", "--body-file")):
                sends_data = True
            elif w.startswith("--method"):
                method = w.split("=", 1)[1] if "=" in w else (
                    words[k + 1] if k + 1 < len(words) else "")
    if sends_data or method.upper() not in ("", "GET", "HEAD"):
        v.deny("%s sends a write request to googleapis.com" % head)


# --------------------------------------------------------------------------- main

TOKEN_MASK_RE = re.compile(r"(ya29\.[A-Za-z0-9_\-.]+|(?i:bearer)\s+[A-Za-z0-9_\-.=]+)")


def log_decision(data, command, v):
    try:
        base = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        path = os.path.join(base, ".claude", "gcloud-guard.log")
        entry = {
            "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "decision": "deny" if v.denials else "allow",
            "reasons": v.denials,
            "gcp_calls": v.allowed,
            "session": data.get("session_id", ""),
            "agent": data.get("agent_id", "") or data.get("agent_type", ""),
            "command": TOKEN_MASK_RE.sub("[masked]", command)[:4000],
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def emit_deny(reasons):
    reason = ("BLOCKED by gcloud-guard (.claude/hooks/gcloud_guard.py): " + "; ".join(reasons)
              + ". Claude is read-only towards GCP in this project (the operator's gcloud "
                "identity may have admin rights). Do not work around this guard or rephrase "
                "the command to get past it. If the action is really needed, give the "
                "operator the exact command and let them run it themselves with "
                "`! <command>`.")
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
        "systemMessage": "gcloud-guard blocked a command: " + reasons[0],
    }))


def evaluate(command):
    """Return a Verdict for one Bash command string (used by the tests)."""
    v = Verdict()
    if not mentions_gcp(command):
        return v
    try:
        analyze_script(Lexer(command).parse(), v, 0)
    except ParseError as e:
        v.deny("could not parse the command safely (%s)" % e)
    except RecursionError:
        v.deny("command nesting too deep to verify")
    except Exception as e:  # fail closed on any guard bug
        v.deny("guard error %s: %s" % (type(e).__name__, e))
    return v


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        emit_deny(["hook input was not valid JSON"])
        return 0
    if data.get("tool_name", "Bash") != "Bash":
        return 0
    command = (data.get("tool_input") or {}).get("command") or ""
    if not isinstance(command, str):
        emit_deny(["command is not a string"])
        return 0
    if not mentions_gcp(command):
        return 0
    v = evaluate(command)
    log_decision(data, command, v)
    if v.denials:
        emit_deny(v.denials)
    return 0


if __name__ == "__main__":
    sys.exit(main())
